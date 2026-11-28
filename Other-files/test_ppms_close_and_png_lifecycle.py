"""Deterministic tests for PR #7 Section C: close ownership and PNG finalization."""

from __future__ import annotations

import json
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import transport.ppms.state as state_mod
import transport.ppms.ui.panel as panel_mod
from transport.ppms.controllers import visa as visa_ctrl
from transport.ppms.controllers.zurich import ZurichMFLIController
from transport.ppms.engine.runner import PPMSScanRunner, ScanRequest
from transport.ppms.state import PPMSAppState
from transport.ppms.ui.dialogs import ScanRunRecorder
from transport.ppms.ui.panel import PPMSPanelView


def _log_events(recorder: ScanRunRecorder) -> list[dict]:
    return [
        json.loads(line)
        for line in recorder.log_path.read_text(encoding="utf-8").splitlines()
        if line
    ]


class CloseAdmissionAndOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        visa_ctrl._INSTRUMENT_LEASES.clear()

    def tearDown(self) -> None:
        for key, (owner, _label) in list(visa_ctrl._INSTRUMENT_LEASES.items()):
            visa_ctrl.release_instrument_lease(key, owner)
        visa_ctrl._INSTRUMENT_LEASES.clear()

    def _state_with_instruments(self):
        state = PPMSAppState(lambda _msg: None)
        events = []
        lock = threading.Lock()

        def record(label: str) -> None:
            with lock:
                events.append(label)

        for key in ("6221", "830_a", "830_b", "830_c", "2400"):
            state.ppms_instrument_controllers[key].disconnect = (
                lambda k=key: record(f"disconnect:{k}")
            )
        state.ppms_environment_controller = types.SimpleNamespace(
            connected=False,
            disconnect=lambda: record("disconnect:env"),
        )
        state.zurich_controller = ZurichMFLIController(lambda _msg: None)
        state.zurich_controller.mfli_daq = mock.Mock()
        state.zurich_controller.mfli_device = "dev4414"
        lease_key = "LABONE::DEV4414"
        visa_ctrl.acquire_instrument_lease(
            lease_key, state.zurich_controller, "PPMS Zurich MFLI"
        )
        state.zurich_controller.mfli_lease_resource = lease_key
        orig_disconnect = state.zurich_controller.disconnect_mfli

        def wrapped_disconnect():
            try:
                return orig_disconnect()
            finally:
                record("disconnect:mfli")

        state.zurich_controller.disconnect_mfli = wrapped_disconnect
        return state, events, lease_key

    def test_post_close_submissions_are_rejected_atomically(self):
        state, _events, _lease_key = self._state_with_instruments()
        state.safe_close()
        self.assertTrue(state.wait_closed(timeout=5.0))
        with self.assertRaises(RuntimeError):
            state.ppms_executor.submit(lambda: None)
        with self.assertRaises(RuntimeError):
            state.zurich_executor.submit(lambda: None)
        with self.assertRaises(RuntimeError):
            state.submit_scan(lambda: None)

    def test_concurrent_submission_vs_close_never_runs_after_disconnect(self):
        state, events, lease_key = self._state_with_instruments()
        barrier = threading.Barrier(2)
        submitted_ran = threading.Event()
        errors = []

        def submitter():
            barrier.wait(timeout=5.0)
            try:
                state.ppms_executor.submit(submitted_ran.set)
            except RuntimeError as exc:
                errors.append(exc)

        def closer():
            barrier.wait(timeout=5.0)
            state.safe_close()

        t1 = threading.Thread(target=submitter)
        t2 = threading.Thread(target=closer)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        self.assertTrue(state.wait_closed(timeout=5.0))
        self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)
        self.assertIn("disconnect:mfli", events)
        # Either rejected at admission or completed before disconnect.
        if errors:
            self.assertFalse(submitted_ran.is_set())

    def test_queued_auxiliary_work_cancelled_while_queued_scan_completes_safely(self):
        state, events, lease_key = self._state_with_instruments()
        blockers_entered = []
        release_blockers = threading.Event()
        for _ in range(5):
            entered = threading.Event()
            blockers_entered.append(entered)
            state.ppms_executor.submit(
                lambda e=entered: (e.set(), release_blockers.wait(timeout=5.0))
            )
        for entered in blockers_entered:
            self.assertTrue(entered.wait(timeout=5.0))

        aux_ran = threading.Event()
        aux_future = state.ppms_executor.submit(aux_ran.set)

        with tempfile.TemporaryDirectory() as folder:
            recorder = ScanRunRecorder(
                Path(folder), "PPMS", "queued_scan", {"mode": "Current"}, label="PPMS"
            )
            state.run_recorder = recorder
            state.scan_running = True
            runner = PPMSScanRunner(state, post_ui=lambda _cb: None)
            runner._zero_outputs_after_scan = lambda sink=None: (
                events.append("runner:zeroed") or {"6221": "zeroed"}
            )
            runner.nested_scan_worker = lambda *a, **kw: events.append("worker:ran")
            request = ScanRequest(
                mode="Current",
                sequence=((1, 1, 1, 0.0),),
                rate_oe_s=100.0,
                stable_s=0.1,
                approach_code=0,
                transport_settings={"harmonic_passes": ()},
                total_points=1,
                sr830_tc_code=10,
            )
            state.submit_scan(runner.run, request, None)

            state.safe_close()
            self.assertTrue(aux_future.cancelled())
            self.assertFalse(recorder.closed)
            self.assertIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

            release_blockers.set()
            self.assertTrue(state.wait_closed(timeout=5.0))
            self.assertFalse(aux_ran.is_set())
            self.assertTrue(recorder.closed)
            self.assertIn("runner:zeroed", events)
            self.assertLess(
                events.index("runner:zeroed"), events.index("disconnect:mfli")
            )
            self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

    def test_timeout_reports_pending_shutdown_and_retains_ownership_until_task_exits(self):
        state, events, lease_key = self._state_with_instruments()
        started = threading.Event()
        release = threading.Event()
        warnings = []
        warning_logged = threading.Event()

        def slow_task():
            started.set()
            release.wait(timeout=5.0)
            events.append("task:finished")

        def warn(msg: str) -> None:
            warnings.append(msg)
            if "pending" in msg.lower():
                warning_logged.set()

        state.ppms_executor.submit(slow_task)
        self.assertTrue(started.wait(timeout=5.0))

        with mock.patch.object(state_mod, "PPMS_CLOSE_DRAIN_TIMEOUT_S", 0.05):
            state.safe_close(log_warning=warn)
            self.assertTrue(warning_logged.wait(timeout=2.0))
            self.assertFalse(state.wait_closed(timeout=0.05))
            self.assertNotIn("disconnect:mfli", events)
            self.assertIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

            release.set()
            self.assertTrue(state.wait_closed(timeout=5.0))

        self.assertLess(events.index("task:finished"), events.index("disconnect:mfli"))
        self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

    def test_queued_output_off_not_cancelled_while_queued_auxiliary_work_is_cancelled(self):
        state, events, lease_key = self._state_with_instruments()
        blockers_entered = []
        release_blockers = threading.Event()
        for _ in range(5):
            entered = threading.Event()
            blockers_entered.append(entered)
            state.ppms_executor.submit(
                lambda e=entered: (e.set(), release_blockers.wait(timeout=5.0))
            )
        for entered in blockers_entered:
            self.assertTrue(entered.wait(timeout=5.0))

        aux_ran = threading.Event()
        aux_future = state.ppms_executor.submit(aux_ran.set)
        output_off_ran = threading.Event()
        output_off_future = state.submit_output_off(
            lambda: (events.append("output_off:ran"), output_off_ran.set())
        )

        state.safe_close()
        self.assertTrue(aux_future.cancelled())
        self.assertFalse(output_off_future.cancelled())
        self.assertIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

        release_blockers.set()
        self.assertTrue(state.wait_closed(timeout=5.0))
        self.assertFalse(aux_ran.is_set())
        self.assertTrue(output_off_ran.is_set())
        self.assertLess(events.index("output_off:ran"), events.index("disconnect:mfli"))
        self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

    def test_timeout_forces_6221_2400_outputs_off_while_retaining_ownership(self):
        state, events, lease_key = self._state_with_instruments()
        forced_off = threading.Event()
        forced_keys = set()
        for key in ("6221", "2400"):
            ctrl = state.ppms_instrument_controllers[key]
            ctrl.safe_output_off = lambda k=key: (
                events.append(f"safe_output_off:{k}"),
                forced_keys.add(k),
                forced_off.set() if len(forced_keys) == 2 else None,
            )

        started = threading.Event()
        release = threading.Event()
        warning_logged = threading.Event()

        def slow_task():
            started.set()
            release.wait(timeout=5.0)
            events.append("task:finished")

        def warn(msg: str) -> None:
            if "pending" in msg.lower():
                warning_logged.set()

        state.ppms_executor.submit(slow_task)
        self.assertTrue(started.wait(timeout=5.0))

        with mock.patch.object(state_mod, "PPMS_CLOSE_DRAIN_TIMEOUT_S", 0.05):
            state.safe_close(log_warning=warn)
            self.assertTrue(warning_logged.wait(timeout=2.0))
            self.assertTrue(forced_off.wait(timeout=2.0))
            self.assertEqual(forced_keys, {"6221", "2400"})
            self.assertFalse(state.wait_closed(timeout=0.05))
            self.assertNotIn("disconnect:mfli", events)
            self.assertIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

            release.set()
            self.assertTrue(state.wait_closed(timeout=5.0))

        self.assertLess(events.index("task:finished"), events.index("disconnect:mfli"))
        self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)

    def test_app_shell_close_falls_back_to_state_safe_close_when_panel_close_raises(self):
        from transport.ppms.app_shell import AppShell

        state, events, lease_key = self._state_with_instruments()
        harness = object.__new__(AppShell)
        logs = []
        posted = []
        destroyed = threading.Event()
        harness.state = state
        harness.closing = False
        harness.append_log = logs.append
        harness.post_ui = lambda cb: (posted.append(cb), cb())
        harness.root = types.SimpleNamespace(destroy=destroyed.set)
        harness.ppms_panel = types.SimpleNamespace(
            safe_close_ppms=mock.Mock(side_effect=RuntimeError("panel close boom"))
        )

        with mock.patch("transport.ppms.app_shell.messagebox.askyesno", return_value=True):
            AppShell.request_close(harness)

        self.assertTrue(destroyed.wait(timeout=5.0))
        self.assertTrue(state.closed)
        self.assertTrue(state.wait_closed(timeout=5.0))
        self.assertIn("disconnect:mfli", events)
        self.assertNotIn(lease_key, visa_ctrl._INSTRUMENT_LEASES)
        self.assertTrue(any("panel close boom" in msg for msg in logs))


class PngFinalizationTests(unittest.TestCase):
    def _make_panel_and_recorder(self, folder: Path, name: str = "run"):
        state = PPMSAppState(lambda _msg: None)
        panel = PPMSPanelView.__new__(PPMSPanelView)
        panel.state = state
        panel.root = mock.Mock()
        panel.ppms_plot_frame = mock.Mock()
        panel._redraw_ppms_transport_plot = mock.Mock()
        panel.on_scan_finished = mock.Mock()
        posted = []
        panel.shell = types.SimpleNamespace(
            closing=False,
            post_ui=posted.append,
            thread_log=lambda _msg: None,
        )
        recorder = ScanRunRecorder(folder, "PPMS", name, {"mode": "Current"}, label="PPMS")
        state.run_recorder = recorder
        state.scan_rows = [{"field_oe": 0.0}]
        return state, panel, recorder, posted

    def test_delayed_png_callback_times_out_records_outcome_and_never_touches_next_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            state, panel, recorder1, posted = self._make_panel_and_recorder(folder, "run1")
            try:
                with (
                    mock.patch.object(panel_mod, "save_scan_plot_snapshots") as save_mock,
                    mock.patch.object(
                        panel_mod.threading.Event,
                        "wait",
                        return_value=False,
                    ),
                ):
                    panel.capture_plot_snapshots(recorder1, 1)

                self.assertEqual(len(posted), 1)
                save_mock.assert_not_called()
                events1 = _log_events(recorder1)
                snap_events = [e for e in events1 if e["event"] == "plot_snapshots"]
                self.assertEqual(len(snap_events), 1)
                self.assertEqual(snap_events[0]["status"], "timed_out")
                self.assertFalse(snap_events[0]["saved"])
                recorder1.close("completed", points_saved=1)

                # Start a new run before the delayed UI callback finally executes.
                recorder2 = ScanRunRecorder(folder, "PPMS", "run2", {"mode": "Current"}, label="PPMS")
                state.run_recorder = recorder2
                with mock.patch.object(panel_mod, "save_scan_plot_snapshots") as save_mock:
                    posted[0]()
                    save_mock.assert_not_called()
                events2 = _log_events(recorder2)
                self.assertEqual([e for e in events2 if e["event"] == "plot_snapshots"], [])
                recorder2.close("completed", points_saved=0)
            finally:
                state.safe_close()

    def test_close_during_runner_records_skipped_snapshot_before_run_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, panel, recorder, _posted = self._make_panel_and_recorder(Path(tmp), "closed_run")
            try:
                state.closed = True
                panel.shell.closing = True
                runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
                runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}
                runner.nested_scan_worker = mock.Mock()
                request = ScanRequest(
                    mode="Current",
                    sequence=((1, 1, 1, 0.0),),
                    rate_oe_s=100.0,
                    stable_s=0.1,
                    approach_code=0,
                    transport_settings={"harmonic_passes": ()},
                    total_points=1,
                    sr830_tc_code=10,
                )
                runner.run(request, sink=panel)

                self.assertTrue(recorder.closed)
                names = [e["event"] for e in _log_events(recorder)]
                self.assertIn("plot_snapshots", names)
                self.assertIn("run_finished", names)
                self.assertLess(names.index("plot_snapshots"), names.index("run_finished"))
                snap = [e for e in _log_events(recorder) if e["event"] == "plot_snapshots"][0]
                self.assertEqual(snap["status"], "skipped")
                self.assertEqual(snap["reason"], "closing")
            finally:
                state.safe_close()

    def test_started_png_snapshot_that_times_out_records_once_and_never_writes_after_run_finished(self):
        import transport.ppms.ui.theme as theme_mod

        with tempfile.TemporaryDirectory() as tmp:
            state, panel, recorder, posted = self._make_panel_and_recorder(
                Path(tmp), "started_timeout"
            )
            try:
                redraw_entered = threading.Event()
                release_redraw = threading.Event()
                callback_done = threading.Event()

                def slow_redraw():
                    redraw_entered.set()
                    release_redraw.wait(timeout=5.0)

                panel._redraw_ppms_transport_plot = slow_redraw
                real_event_wait = threading.Event.wait

                def wait_after_started(ev, timeout=None):
                    if timeout == 2.0 and ev is not redraw_entered:
                        self.assertTrue(real_event_wait(redraw_entered, timeout=2.0))
                        return False
                    return real_event_wait(ev, timeout=timeout)

                def run_ui_callback():
                    try:
                        posted[0]()
                    finally:
                        callback_done.set()

                with (
                    mock.patch.object(theme_mod, "SCAN_PLOT_SNAPSHOT_SETTLE_S", 0.0),
                    mock.patch.object(theme_mod, "save_plot_canvas_snapshot") as grab_mock,
                    mock.patch.object(
                        panel_mod.threading.Event,
                        "wait",
                        side_effect=wait_after_started,
                        autospec=True,
                    ),
                ):
                    worker = threading.Thread(
                        target=lambda: panel.capture_plot_snapshots(recorder, 1)
                    )
                    worker.start()
                    # Wait until post_ui has been called, then run the UI callback on a UI thread.
                    for _ in range(200):
                        if posted:
                            break
                        threading.Event().wait(0.01)
                    self.assertEqual(len(posted), 1)
                    ui_thread = threading.Thread(target=run_ui_callback)
                    ui_thread.start()
                    worker.join(timeout=5.0)
                    self.assertFalse(worker.is_alive())

                    # Close the run (writes run_finished) while the UI callback is still blocked.
                    recorder.close("completed", points_saved=1)
                    release_redraw.set()
                    ui_thread.join(timeout=5.0)
                    self.assertTrue(callback_done.is_set())
                    grab_mock.assert_not_called()

                events = _log_events(recorder)
                names = [e["event"] for e in events]
                snap_events = [e for e in events if e["event"] == "plot_snapshots"]
                self.assertEqual(len(snap_events), 1)
                self.assertEqual(snap_events[0]["status"], "timed_out")
                self.assertFalse(snap_events[0]["saved"])
                self.assertLess(names.index("plot_snapshots"), names.index("run_finished"))
                self.assertEqual(names[-1], "run_finished")
                self.assertEqual(list(recorder.directory.glob("*.png")), [])
            finally:
                state.safe_close()

    def test_started_png_snapshot_finishing_at_timeout_boundary_records_only_once(self):
        import transport.ppms.ui.theme as theme_mod

        with tempfile.TemporaryDirectory() as tmp:
            state, panel, recorder, posted = self._make_panel_and_recorder(
                Path(tmp), "boundary_saved"
            )
            try:
                real_event_wait = threading.Event.wait

                def wait_that_runs_callback_and_reports_timeout(ev, timeout=None):
                    if timeout == 2.0:
                        posted[0]()
                        return False
                    return real_event_wait(ev, timeout=timeout)

                with (
                    mock.patch.object(theme_mod, "SCAN_PLOT_SNAPSHOT_SETTLE_S", 0.0),
                    mock.patch.object(theme_mod, "save_plot_canvas_snapshot"),
                    mock.patch.object(
                        panel_mod.threading.Event,
                        "wait",
                        side_effect=wait_that_runs_callback_and_reports_timeout,
                        autospec=True,
                    ),
                ):
                    panel.capture_plot_snapshots(recorder, 1)

                recorder.close("completed", points_saved=1)
                snap_events = [
                    e for e in _log_events(recorder) if e["event"] == "plot_snapshots"
                ]
                self.assertEqual(len(snap_events), 1)
                self.assertEqual(snap_events[0]["status"], "saved")
                self.assertTrue(snap_events[0]["saved"])
            finally:
                state.safe_close()

    def test_successful_png_snapshot_still_emits_thread_log_line(self):
        import transport.ppms.ui.theme as theme_mod

        with tempfile.TemporaryDirectory() as tmp:
            state, panel, recorder, posted = self._make_panel_and_recorder(
                Path(tmp), "logged_save"
            )
            try:
                logs = []
                panel.shell.thread_log = logs.append
                panel.shell.post_ui = lambda cb: (posted.append(cb), cb())

                with (
                    mock.patch.object(theme_mod, "SCAN_PLOT_SNAPSHOT_SETTLE_S", 0.0),
                    mock.patch.object(theme_mod, "save_plot_canvas_snapshot"),
                ):
                    panel.capture_plot_snapshots(recorder, 1)

                recorder.close("completed", points_saved=1)
                self.assertTrue(
                    any("plot snapshot:" in line and "saved" in line for line in logs)
                )
            finally:
                state.safe_close()


if __name__ == "__main__":
    unittest.main()
