"""Regressions of the 2026-12-01 upstream refactor review
(docs/PPMS_UPSTREAM_REVIEW_2026-12-01.md).  No Tk window, no instrument.
"""
import json
import queue
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import transport.ppms.app_shell as app_shell_mod
import transport.ppms.controllers.zurich as zurich_mod
import transport.ppms.engine.runner as runner_mod
import transport.ppms.state as state_mod
import transport.ppms.ui.panel as panel_mod
from transport.core.scan_recording import ScanRunRecorder
from transport.ppms.app_shell import AppShell
from transport.ppms.engine.errors import PPMSScanCancelled
from transport.ppms.engine.runner import PPMSScanRunner, ScanRequest, format_scan_duration
from transport.ppms.state import PPMSAppState
from test_ppms_sr830_tc import build_ppms_panel


def field_request(mode):
    return ScanRequest(
        mode=mode, sequence=(), rate_oe_s=100.0, stable_s=0.0, approach_code=0,
        transport_settings={"harmonic_passes": ({"active_lockins": ()},)},
        total_points=0, sr830_tc_code=10,
    )


class MotorReadbackTests(unittest.TestCase):
    def test_a_motor_read_updates_the_angle_alone(self):
        panel, _ttk = build_ppms_panel()
        before = dict(temperature_k=300.0, field_oe=1234.0)
        panel.state.last_readback = dict(before)
        panel.on_motor_readback(dict(angle_deg=12.5, status="Moving"))
        self.assertEqual(panel.ppms_angle_live_var.get(), "12.5000° / Moving")
        self.assertEqual(panel.state.last_readback, before)

    def test_the_angle_scan_reports_motor_reads_to_the_motor_sink(self):
        class Motor:
            def __init__(self, _active):
                self.on_read = None

            def read(self):
                self.on_read(dict(angle_deg=26.0, status="Moving"))
                raise RuntimeError("stop here")

        state = PPMSAppState()
        state.ppms_environment_controller = mock.Mock()
        runner = PPMSScanRunner(state, post_ui=lambda callback: callback())
        runner.configure_transport_scan = mock.Mock()
        runner._stop_transport_source = mock.Mock()
        sink = mock.Mock()
        settings = dict(scan_mode="Angle", nested={"angle": (30.0,), "temperature": (None,)},
                        slowdown=1, active_lockins=())
        with mock.patch.object(runner_mod, "PPMSMotorDebug", Motor), \
                self.assertRaisesRegex(Exception, "stop here"):
            runner.nested_scan_worker(((1, 1, 1, 0.0),), 100.0, 0.5, 1, settings, sink=sink)
        sink.on_motor_readback.assert_called_once_with(dict(angle_deg=26.0, status="Moving"))
        sink.on_environment_readback.assert_not_called()


class ControlStateTests(unittest.TestCase):
    def ready_panel(self):
        """Connected and confirmed, with the 6221 connected and no lock-in
        ticked Measure: every instrument the scan needs is there."""
        panel, _ttk = build_ppms_panel()
        panel.state.ppms_environment_controller = mock.Mock(connected=True, backend="fake")
        panel.state.ppms_instrument_controllers["6221"] = mock.Mock(connected=True)
        for selected in panel.ppms_lockin_selection.values():
            selected.set(False)
        panel.ppms_control_safety_var.set(True)
        return panel

    def test_start_waits_for_every_instrument_the_scan_needs(self):
        """(2026-12-12 layout) Start stays greyed while an instrument the
        chosen scan needs is not connected: the PPMS, the 6221 and each
        lock-in ticked Measure; the Instruments bar names them."""
        panel = self.ready_panel()
        panel._update_ppms_control_ui()
        start = panel.ppms_field_scan_start_button
        self.assertEqual(start.options["state"], "normal")
        self.assertEqual(panel.ppms_instruments_note_var.get(), "2400, SR830-1, SR830-2, SR830-3, Zurich not connected")
        panel.show_ppms_connections(False)
        panel.ppms_lockin_selection["830_a"].set(True)
        panel._update_ppms_control_ui()
        self.assertEqual(start.options["state"], "disabled")
        self.assertEqual(panel.ppms_instruments_note_var.get(), "Needed for this scan: SR830-1 not connected")
        panel.state.ppms_instrument_controllers["830_a"].connect("GPIB0::8::INSTR")
        panel._update_ppms_control_ui()
        self.assertEqual(start.options["state"], "normal")
        panel.state.ppms_instrument_controllers["6221"].connected = False
        panel._update_ppms_control_ui()
        self.assertEqual(start.options["state"], "disabled")
        self.assertEqual(panel.ppms_instruments_note_var.get(), "Needed for this scan: 6221 not connected")

    def test_one_red_button_and_manual_locked_while_scanning(self):
        panel = self.ready_panel()
        panel.state.scan_running = True
        panel._update_ppms_control_ui()
        self.assertIsNone(panel.ppms_field_scan_start_button.grid_options, "Start hidden")
        self.assertIsNotNone(panel.ppms_field_scan_stop_button.grid_options, "Stop shown")
        self.assertEqual(panel.ppms_field_scan_stop_button.options["state"], "normal")
        self.assertEqual(panel.ppms_zero_persist_button.options["state"], "normal")
        self.assertEqual(panel.ppms_manual_note_var.get(), "Locked while scan runs")
        for widget in panel.ppms_control_widgets:
            self.assertIn(widget.options["state"], ("disabled",), widget.options.get("text"))
        panel.state.scan_running = False
        panel._update_ppms_control_ui()
        self.assertIsNone(panel.ppms_field_scan_stop_button.grid_options, "Stop hidden")
        self.assertIsNotNone(panel.ppms_field_scan_start_button.grid_options, "Start shown")
        self.assertEqual(panel.ppms_manual_note_var.get(), "")

    def test_controls_are_greyed_at_start_up(self):
        panel, _ttk = build_ppms_panel()
        self.assertEqual(panel.ppms_field_scan_start_button.options["state"], "disabled")

    def test_the_end_of_a_scan_enables_the_controls_again(self):
        panel = self.ready_panel()
        panel.state.scan_running = True
        panel._update_ppms_control_ui()
        self.assertEqual(panel.ppms_field_scan_start_button.options["state"], "disabled")
        panel.state.scan_running = False
        panel._update_ppms_control_ui()
        self.assertEqual(panel.ppms_field_scan_start_button.options["state"], "normal")

    def test_instrument_boxes_are_disabled_during_a_scan(self):
        panel = self.ready_panel()
        panel.state.scan_running = True
        panel._update_ppms_control_ui()
        for key, button in panel.ppms_device_connect_buttons.items():
            self.assertEqual(button.options["state"], "disabled", key)
            self.assertEqual(panel.ppms_device_resource_widgets[key].options["state"], "disabled", key)

    def test_disconnect_ends_not_connected(self):
        panel = self.ready_panel()
        panel.state.ppms_environment_controller.read_environment.return_value = {
            "field_oe": 0.0,
            "field_status": "StablePersistent",
        }
        panel.disconnect_ppms_environment()
        self.assertEqual(panel.ppms_connection_var.get(), "Not connected")

    def test_changing_the_interface_resets_the_port(self):
        panel, _ttk = build_ppms_panel()
        default = panel.ppms_port_var.get()
        panel.ppms_port_var.set(12345)
        panel._on_ppms_backend_changed()
        self.assertEqual(panel.ppms_port_var.get(), default)

    def test_unknown_approach_and_end_mode_labels_are_refused(self):
        panel, _ttk = build_ppms_panel()
        for convert in (panel._ppms_temperature_approach_code, panel._ppms_field_approach_code,
                        panel._ppms_field_mode_code):
            with self.assertRaises(ValueError):
                convert("something else")

    def test_a_large_motor_move_needs_a_yes(self):
        panel, _ttk = build_ppms_panel()
        for answer in (True, False):
            with self.subTest(answer=answer), \
                    mock.patch.object(panel_mod.messagebox, "askyesno", return_value=answer) as ask:
                self.assertIs(panel._confirm_large_motor_move(0.0, 90.0), answer)
                self.assertEqual(ask.call_args.kwargs["default"], "no")


class ErrorWindowTests(unittest.TestCase):
    def test_the_end_of_scan_error_window_opens_after_the_queue_callback(self):
        panel, _ttk = build_ppms_panel()
        later = []
        panel.root = types.SimpleNamespace(after=lambda _ms, show: later.append(show))
        with mock.patch.object(panel_mod.messagebox, "showerror") as popup:
            panel.on_scan_finished(
                mode="Field", outcome="error", status="Failed: x", results={"6221": "zeroed"},
                outputs_confirmed=True, field_note="", error=OSError("x"), problems=["log"])
            popup.assert_not_called()
            for show in later:
                show()
        self.assertEqual([c.args[0] for c in popup.call_args_list], ["PPMS Field scan", "PPMS run log"])


class ScanEndTests(unittest.TestCase):
    def run_scan(self, mode, worker, closed=False, field_note=""):
        state = PPMSAppState()
        state.ppms_environment_controller = mock.Mock(connected=False)
        runner = PPMSScanRunner(state, post_ui=lambda callback: callback())
        runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}

        def nested(*_args, **_kwargs):
            state.scan_field_note = field_note
            worker(state)

        runner.nested_scan_worker = nested
        runner.close_run = mock.Mock(return_value=[])
        sink = mock.Mock()
        runner.run(field_request(mode), sink=sink)
        return runner.close_run.call_args, sink

    def test_stop_and_failure_statuses_in_every_kind_of_mode(self):
        def stopped(state):
            state.scan_stop_event.set()
            raise PPMSScanCancelled("stopped")

        def failed(state):
            state.scan_stop_event.set()
            raise OSError("CSV write failed")

        for mode in ("Field", "Temperature", "Angle", "Current", "Angle+Field"):
            with self.subTest(mode=mode):
                call, sink = self.run_scan(mode, stopped)
                self.assertEqual(call.args[0], "stopped")
                self.assertTrue(call.kwargs["status"].startswith("Stopped; 6221 zeroed"))
                call, sink = self.run_scan(mode, failed)
                self.assertEqual(call.args[0], "error")
                self.assertTrue(call.kwargs["status"].startswith("Failed: CSV write failed"))
                self.assertIsInstance(sink.on_scan_finished.call_args.kwargs["error"], OSError)

    def test_closing_the_program_keeps_the_field_note_in_the_status(self):
        call, _sink = self.run_scan(
            "Field", lambda state: setattr(state, "closed", True), field_note="field ramping to 0 Oe")
        self.assertEqual(call.kwargs["stop_reason"], "the program closing")
        self.assertIn("field ramping to 0 Oe", call.kwargs["status"])

    def test_durations_round_up(self):
        self.assertEqual(format_scan_duration(12.2), "13 s")


class RunLogNoteTests(unittest.TestCase):
    def test_a_controller_log_line_is_a_note_of_the_running_scan(self):
        shell = AppShell.__new__(AppShell)
        shell.post_ui = lambda callback: None
        shell.state = PPMSAppState(shell.thread_log)
        with tempfile.TemporaryDirectory() as folder:
            recorder = ScanRunRecorder(Path(folder), "PPMS", "scan", label="PPMS")
            shell.state.run_recorder = recorder
            shell.state.logger("PPMS field setpoint: 0 Oe")
            lines = [json.loads(line) for line in recorder.log_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["text"] for e in lines if e["event"] == "note"], ["PPMS field setpoint: 0 Oe"])


class InstrumentCommandTests(unittest.TestCase):
    def test_safe_off_lists(self):
        controllers = PPMSAppState().ppms_instrument_controllers
        self.assertEqual(controllers["6221"].safe_off_commands, ("SOUR:WAVE:ABOR", "CURR 0", "OUTP OFF"))
        self.assertEqual(controllers["2400"].safe_off_commands, ("OUTP OFF",))
        self.assertEqual(zurich_mod.K6221_OUTPUT_LOW_FLOATING, "OUTP:LTE OFF")

    def test_the_scan_worker_refuses_two_harmonics_without_md(self):
        state = PPMSAppState()
        state.zurich_controller = mock.MagicMock(mfli_connected=True, mfli_device="dev4435")
        state.zurich_has_md = False
        runner = PPMSScanRunner(state, post_ui=lambda callback: None)
        runner._active_request = types.SimpleNamespace(zurich_enabled=True, zurich_harmonic="1+2")
        runner._zurich_configured = False
        with self.assertRaisesRegex(RuntimeError, "no MF-MD option"):
            runner._configure_zurich_for_scan()
        state.zurich_controller.configure_mfli.assert_not_called()

    def test_windows_connects_the_mfli_through_zhinst_core(self):
        core = mock.Mock()
        core.ziDAQServer.side_effect = RuntimeError("core reached")
        controller = zurich_mod.ZurichMFLIController(lambda _message: None)
        controller._mfli_reachable_servers = lambda **_kwargs: ([("127.0.0.1", 8004)], ["ok"])
        with mock.patch.object(zurich_mod, "zi_core", core), \
                mock.patch.object(zurich_mod, "acquire_instrument_lease"), \
                mock.patch.object(zurich_mod, "release_instrument_lease"), \
                mock.patch.object(zurich_mod.LabOneCAPIAdapter, "__init__", side_effect=AssertionError("C API")) as capi, \
                mock.patch.object(zurich_mod.LabOneDotNetAdapter, "__init__", side_effect=AssertionError(".NET")) as dotnet, \
                mock.patch.object(zurich_mod.sys, "platform", "win32"), \
                self.assertRaisesRegex(RuntimeError, "core reached"):
            controller.connect_mfli("dev4435")
        capi.assert_not_called()
        dotnet.assert_not_called()


class CloseTests(unittest.TestCase):
    def state(self, events):
        state = PPMSAppState(lambda _message: None)
        state.ppms_environment_controller = mock.Mock(connected=False)
        state.zurich_controller = mock.Mock()
        for key, controller in state.ppms_instrument_controllers.items():
            controller.safe_output_off = lambda key=key: events.append(f"off {key}")
            controller.disconnect = lambda key=key: events.append(f"disconnect {key}")
        return state

    def hung_task(self, state):
        release, started = threading.Event(), threading.Event()
        future = state.ppms_executor.submit(lambda: (started.set(), release.wait(10)))
        self.assertTrue(started.wait(5))
        self.addCleanup(release.set)
        return release, future

    def test_a_hung_task_frees_the_window_but_is_not_a_completed_shutdown(self):
        events = []
        state = self.state(events)
        release, future = self.hung_task(state)
        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.2):
            state.safe_close()
            self.assertTrue(state.wait_window_may_close(5.0))
        self.assertFalse(state.wait_closed(0), "the hardware shutdown has not completed")
        self.assertIn("off 6221", events)
        self.assertIn("off 2400", events)
        self.assertFalse(any(e.startswith("disconnect") for e in events), "task still in flight")
        owners = [t for t in threading.enumerate() if t.name == "ppms-close-owner" and t.is_alive()]
        self.assertTrue(owners and not any(t.daemon for t in owners), "the process waits for the cleanup")
        release.set()
        future.result(5)
        self.assertTrue(state.wait_closed(5.0))
        self.assertIn("disconnect 6221", events)

    def test_the_time_limit_covers_a_hung_output_off(self):
        events, unstick = [], threading.Event()
        state = self.state(events)
        state.ppms_instrument_controllers["6221"].safe_output_off = lambda: unstick.wait(10)
        release, _future = self.hung_task(state)
        self.addCleanup(unstick.set)
        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.2):
            state.safe_close()
            self.assertTrue(state.wait_window_may_close(5.0))
        self.assertFalse(state.wait_closed(0))
        unstick.set()
        release.set()
        self.assertTrue(state.wait_closed(5.0))

    def test_the_time_limit_covers_a_hung_disconnect_with_nothing_in_flight(self):
        unstick = threading.Event()
        state = self.state([])
        state.ppms_instrument_controllers["6221"].disconnect = lambda: unstick.wait(10)
        self.addCleanup(unstick.set)
        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.2):
            state.safe_close()
        self.assertTrue(state.wait_window_may_close(0))
        self.assertFalse(state.wait_closed(0))
        unstick.set()
        self.assertTrue(state.wait_closed(5.0))

    def test_a_scan_has_no_time_limit(self):
        state = self.state([])
        state.scan_running = True
        release, _future = self.hung_task(state)
        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.05):
            state.safe_close()
            self.assertFalse(state.wait_window_may_close(0.5))
        release.set()
        self.assertTrue(state.wait_closed(5.0))
        self.assertTrue(state.wait_window_may_close(0))

    def test_the_window_warns_before_closing_on_an_unfinished_shutdown(self):
        state = self.state([])
        release, _future = self.hung_task(state)
        destroyed = threading.Event()
        shell = AppShell.__new__(AppShell)
        shell.closing, shell.state = False, state
        shell.root = mock.Mock()
        shell.root.destroy.side_effect = destroyed.set
        shell.post_ui = lambda callback: callback()
        shell.safe_close_hardware = lambda **kw: state.safe_close(**kw)
        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.2), \
                mock.patch.object(app_shell_mod.messagebox, "askyesno", return_value=True) as ask:
            shell.request_close()
            self.assertTrue(destroyed.wait(5.0))
        self.assertEqual(ask.call_count, 2)
        self.assertIn("shutdown not finished", ask.call_args_list[1].args[0])
        self.assertFalse(state.wait_closed(0))
        release.set()
        self.assertTrue(state.wait_closed(5.0))


class LegacyBridgeTests(unittest.TestCase):
    def test_a_late_reply_is_not_taken_for_the_next_request(self):
        bridge = zurich_mod.LegacyMFLIBridge.__new__(zurich_mod.LegacyMFLIBridge)
        bridge.responses = queue.Queue()
        bridge.diagnostics = []
        bridge.process = None
        bridge.responses.put({"ok": True, "id": 4, "autorange": {}})  # late, timed out earlier
        bridge.responses.put({"ok": True, "id": 5, "sample": {"x": 1}})
        reply = bridge._receive(1.0, 5)
        self.assertEqual(reply["sample"], {"x": 1})
        self.assertTrue(any("request 4" in line for line in bridge.diagnostics))


if __name__ == "__main__":
    unittest.main()
