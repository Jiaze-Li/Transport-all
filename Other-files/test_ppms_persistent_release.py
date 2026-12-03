"""Deterministic offline tests for mandatory PPMS Persistent release and Zero field + 300 K return."""

from __future__ import annotations

import threading
import types
import unittest
from concurrent.futures import Future
from unittest import mock

import transport.ppms.engine.field_lifecycle as lifecycle_mod
import transport.ppms.ui.panel as panel_mod
from transport.ppms.engine.errors import PPMSFieldScanError
from transport.ppms.engine.field_lifecycle import (
    finalize_ppms_field_persistent,
    is_ppms_field_driven_stable,
    run_zero_field_and_300k_workflow,
)
from transport.ppms.engine.macro import MacroRunner
from transport.ppms.engine.runner import PPMSScanRunner, ScanRequest, ppms_field_is_ready
from transport.ppms.protocol import (
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S,
    PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN,
)
from transport.ppms.state import PPMSAppState
from transport.ppms.ui.panel import PPMSPanelView


class ImmediateExecutor:
    def submit(self, fn, /, *args, **kwargs):
        fut = Future()
        try:
            fut.set_result(fn(*args, **kwargs))
        except BaseException as error:
            fut.set_exception(error)
        return fut


class FakeVar:
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


def env_reading(
    field_oe=0.0,
    field_status="StablePersistent",
    temperature_k=300.0,
    temperature_status="Stable",
):
    return {
        "field_oe": float(field_oe),
        "field_status": field_status,
        "temperature_k": float(temperature_k),
        "temperature_status": temperature_status,
    }


class FakeRemote:
    def __init__(self, readings=None, *, connected=True):
        self.connected = connected
        self._readings = list(readings or [env_reading()])
        self.field_calls = []
        self.temp_calls = []
        self.disconnect_calls = 0
        self.set_field_error = None
        self.set_temp_error = None

    def read_environment(self):
        if not self.connected:
            raise RuntimeError("PPMS remote interface is not connected")
        if len(self._readings) > 1:
            return dict(self._readings.pop(0))
        return dict(self._readings[0])

    def set_field(self, target_oe, rate_oe_s, approach_code, mode_code):
        if self.set_field_error is not None:
            raise self.set_field_error
        self.field_calls.append((float(target_oe), float(rate_oe_s), int(approach_code), int(mode_code)))
        return self.read_environment()

    def set_temperature(self, target_k, rate_k_min, approach_code=0):
        if self.set_temp_error is not None:
            raise self.set_temp_error
        self.temp_calls.append((float(target_k), float(rate_k_min), int(approach_code)))
        return self.read_environment()

    def disconnect(self):
        self.disconnect_calls += 1
        self.connected = False


class FinalizePersistentServiceTests(unittest.TestCase):
    def test_already_persistent_at_target_sends_no_command(self):
        remote = FakeRemote([env_reading(5000.0, "StablePersistent")])
        res = finalize_ppms_field_persistent(
            remote, intended_target_oe=5000.0, poll_interval_s=0.0
        )
        self.assertTrue(res.confirmed)
        self.assertEqual(res.outcome, "already_persistent")
        self.assertFalse(res.command_sent)
        self.assertEqual(remote.field_calls, [])

    def test_driven_transitions_to_confirmed_persistent(self):
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven"),
                env_reading(5000.0, "CoolingSwitch"),
                env_reading(5000.0, "CoolingSwitch"),
                env_reading(5000.0, "StablePersistent"),
            ]
        )
        res = finalize_ppms_field_persistent(
            remote, intended_target_oe=5000.0, poll_interval_s=0.0
        )
        self.assertTrue(res.confirmed)
        self.assertEqual(res.outcome, "confirmed_persistent")
        self.assertTrue(res.command_sent)
        self.assertEqual(len(remote.field_calls), 1)
        self.assertEqual(remote.field_calls[0][0], 5000.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_unknown_target_waits_for_ramping_field_before_command(self):
        remote = FakeRemote(
            [
                env_reading(1200.0, "Charging"),
                env_reading(2500.0, "StableDriven"),
                env_reading(2500.0, "CoolingSwitch"),
                env_reading(2500.0, "StablePersistent"),
            ]
        )
        res = finalize_ppms_field_persistent(
            remote, intended_target_oe=None, poll_interval_s=0.0
        )
        self.assertTrue(res.confirmed)
        self.assertEqual(remote.field_calls[0][0], 2500.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_fault_timeout_disconnected_and_denied_never_claim_success(self):
        fault_remote = FakeRemote([env_reading(1000.0, "MagnetFault")])
        fault_res = finalize_ppms_field_persistent(
            fault_remote, intended_target_oe=1000.0, poll_interval_s=0.0
        )
        self.assertFalse(fault_res.confirmed)
        self.assertEqual(fault_res.outcome, "blocked")
        self.assertEqual(fault_remote.field_calls, [])

        timeout_remote = FakeRemote([env_reading(1000.0, "StableDriven")])
        timeout_res = finalize_ppms_field_persistent(
            timeout_remote, intended_target_oe=1000.0, timeout_s=0.0, poll_interval_s=0.0
        )
        self.assertFalse(timeout_res.confirmed)
        self.assertEqual(timeout_res.outcome, "timed_out")
        self.assertIn("MultiVu", timeout_res.message)

        denied_remote = FakeRemote([env_reading(1000.0, "StableDriven")])
        denied_remote.set_field_error = RuntimeError("denied")
        denied_res = finalize_ppms_field_persistent(
            denied_remote, intended_target_oe=1000.0, poll_interval_s=0.0
        )
        self.assertFalse(denied_res.confirmed)
        self.assertEqual(denied_res.outcome, "failed")

        disc_remote = FakeRemote(connected=False)
        disc_res = finalize_ppms_field_persistent(disc_remote)
        self.assertFalse(disc_res.confirmed)
        self.assertEqual(disc_res.outcome, "skipped_disconnected")


class ScanRunnerPersistentLifecycleTests(unittest.TestCase):
    def _make_runner(self, remote):
        state = PPMSAppState()
        state.ppms_environment_controller = remote
        runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}
        return state, runner

    def _request(self, mode="Field"):
        return ScanRequest(
            mode=mode,
            sequence=((1, 1, 1, 5000.0),),
            rate_oe_s=100.0,
            stable_s=0.0,
            approach_code=0,
            transport_settings={"harmonic_passes": ({"active_lockins": ()},)},
            total_points=1,
            sr830_tc_code=10,
        )

    def test_field_scan_completion_preserves_target_and_confirms_persistent(self):
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven", 10.0, "Stable"),
                env_reading(5000.0, "CoolingSwitch", 10.0, "Stable"),
                env_reading(5000.0, "StablePersistent", 10.0, "Stable"),
            ]
        )
        state, runner = self._make_runner(remote)

        def fake_worker(seq, rate, stable, approach, pass_settings, sink=None):
            state.field_ownership.record_target(5000.0)
            state.scan_rows.append({"measured_field_oe": 5000.0})

        runner.nested_scan_worker = fake_worker
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.run(self._request("Field"), sink=None)

        self.assertEqual(len(remote.field_calls), 1)
        self.assertEqual(remote.field_calls[0][0], 5000.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)
        self.assertEqual(remote.temp_calls, [])
        self.assertEqual(len(state.scan_rows), 1)

    def test_non_field_scan_skips_when_persistent_and_persists_when_driven(self):
        already = FakeRemote([env_reading(2000.0, "StablePersistent")])
        _, runner_a = self._make_runner(already)
        runner_a.nested_scan_worker = lambda *a, **k: None
        runner_a.run(self._request("Current"), sink=None)
        self.assertEqual(already.field_calls, [])

        driven = FakeRemote(
            [
                env_reading(2000.0, "StableDriven"),
                env_reading(2000.0, "StablePersistent"),
            ]
        )
        _, runner_b = self._make_runner(driven)
        runner_b.nested_scan_worker = lambda *a, **k: None
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner_b.run(self._request("Temperature"), sink=None)
        self.assertEqual(driven.field_calls[0][0], 2000.0)
        self.assertEqual(driven.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_ordinary_stop_preserves_target_and_confirms_persistent(self):
        remote = FakeRemote(
            [
                env_reading(3000.0, "StableDriven"),
                env_reading(3000.0, "StablePersistent"),
            ]
        )
        state, runner = self._make_runner(remote)

        def fake_stop(*args, **kwargs):
            state.field_ownership.record_target(3000.0)
            state.scan_preserve_on_stop = True
            state.scan_stop_event.set()

        runner.nested_scan_worker = fake_stop
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.run(self._request("Field"), sink=None)
        self.assertEqual(remote.field_calls[0][0], 3000.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_field_error_and_close_zero_to_persistent(self):
        remote = FakeRemote(
            [
                env_reading(0.0, "Discharging"),
                env_reading(0.0, "StablePersistent"),
            ]
        )
        state, runner = self._make_runner(remote)

        def fail_field(*args, **kwargs):
            runner._zero_field_after_interrupted_scan(100.0, 0, None)
            raise PPMSFieldScanError("field timeout")

        runner.nested_scan_worker = fail_field
        sink = mock.Mock()
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.run(self._request("Field"), sink=sink)
        self.assertGreaterEqual(len(remote.field_calls), 1)
        self.assertTrue(all(call[0] == 0.0 and call[3] == 0 for call in remote.field_calls))


class MacroPersistentLifecycleTests(unittest.TestCase):
    def test_macro_without_scan_finalizes_persistent_before_finish(self):
        remote = FakeRemote(
            [
                env_reading(4000.0, "StableDriven"),
                env_reading(4000.0, "StableDriven"),
                env_reading(4000.0, "StablePersistent"),
            ]
        )
        stop_event = threading.Event()
        finished = []
        sink = mock.Mock()
        sink.on_macro_finished.side_effect = finished.append
        runner = MacroRunner(
            environment_controller=remote,
            executor=ImmediateExecutor(),
            macro_stop_event=stop_event,
            is_closed=lambda: False,
            field_ready_fn=ppms_field_is_ready,
            stop_scan_fn=lambda: None,
            post_ui=lambda cb: cb(),
        )
        commands = [(1, "FIELD", (4000.0, 100.0, 0, 1))]
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.start(
                commands,
                sink,
                start_scan=lambda: False,
                is_scan_running=lambda: False,
                schedule_poll=lambda _ms, cb: cb(),
            )
        self.assertFalse(runner.running)
        self.assertEqual(len(finished), 1)
        self.assertIn("Persistent", finished[0])
        self.assertEqual(remote.field_calls[-1][0], 4000.0)
        self.assertEqual(remote.field_calls[-1][3], PPMS_FIELD_END_MODE_PERSISTENT)


class Return300KWorkflowTests(unittest.TestCase):
    def test_zero_persistent_then_low_temp_300k_sequence(self):
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven", 5.0, "Stable"),
                env_reading(0.0, "StablePersistent", 5.0, "Stable"),
                env_reading(0.0, "StablePersistent", 5.0, "Stable"),
                env_reading(0.0, "StablePersistent", 8.0, "Tracking"),
                env_reading(0.0, "StablePersistent", 10.5, "Tracking"),
                env_reading(0.0, "StablePersistent", 300.0, "Stable"),
            ]
        )
        stop_event = threading.Event()
        res = run_zero_field_and_300k_workflow(
            remote,
            stop_event=stop_event,
            is_closed=lambda: False,
            poll_interval_s=0.0,
        )
        self.assertTrue(res.zero_persistent_confirmed)
        self.assertTrue(res.temperature_confirmed)
        self.assertEqual(remote.field_calls[0][0], 0.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)
        # First temperature command from 5 K must be <= 1 K/min; once > 9 K, restores 10 K/min
        self.assertEqual(remote.temp_calls[0][:2], (300.0, 1.0))
        self.assertEqual(remote.temp_calls[1][:2], (300.0, PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN))

    def test_zero_failure_never_starts_300k_warmup(self):
        remote = FakeRemote([env_reading(5000.0, "MagnetFault", 10.0, "Stable")])
        stop_event = threading.Event()
        with self.assertRaises(RuntimeError):
            run_zero_field_and_300k_workflow(
                remote,
                stop_event=stop_event,
                is_closed=lambda: False,
                poll_interval_s=0.0,
            )
        self.assertEqual(remote.temp_calls, [])


class CloseAndDisconnectPersistentTests(unittest.TestCase):
    def test_idle_safe_close_confirms_persistent_before_disconnect(self):
        state = PPMSAppState()
        remote = FakeRemote(
            [
                env_reading(2500.0, "StableDriven"),
                env_reading(2500.0, "StablePersistent"),
            ]
        )
        state.ppms_environment_controller = remote
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            state.safe_close(close_persist_timeout_s=5.0)
        self.assertEqual(remote.field_calls[0][0], 2500.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)
        self.assertEqual(remote.disconnect_calls, 1)

    def test_disconnect_prompts_override_when_persistent_unconfirmed(self):
        panel = PPMSPanelView.__new__(PPMSPanelView)
        panel.state = PPMSAppState()
        panel.state.ppms_executor = ImmediateExecutor()
        panel.shell = types.SimpleNamespace(
            closing=False, post_ui=lambda cb: cb(), thread_log=lambda _m: None
        )
        panel.root = None
        panel._set_ppms_environment_ui = mock.Mock()
        panel._apply_ppms_environment_readback = mock.Mock()
        for name in (
            "ppms_connection_var",
            "ppms_temperature_var",
            "ppms_temperature_status_var",
            "ppms_field_var",
            "ppms_field_status_var",
        ):
            setattr(panel, name, FakeVar(""))
        panel.ppms_control_safety_var = FakeVar(True)
        remote = FakeRemote([env_reading(1000.0, "MagnetFault")])
        panel.state.ppms_environment_controller = remote

        with mock.patch.object(panel_mod.messagebox, "askyesno", return_value=False) as ask:
            panel.disconnect_ppms_environment()
            ask.assert_called_once()
            self.assertEqual(remote.disconnect_calls, 0)

        with mock.patch.object(panel_mod.messagebox, "askyesno", return_value=True):
            panel.disconnect_ppms_environment()
            self.assertEqual(remote.disconnect_calls, 1)


class P1ReviewRegressionTests(unittest.TestCase):
    def _request(self, mode="Field"):
        return ScanRequest(
            mode=mode,
            sequence=((1, 1, 1, 5000.0),),
            rate_oe_s=100.0,
            stable_s=0.0,
            approach_code=0,
            transport_settings={"harmonic_passes": ({"active_lockins": ()},)},
            total_points=1,
            sr830_tc_code=10,
        )

    def test_p1_macro_uses_scan_updated_field_target_not_stale_macro_target(self):
        state = PPMSAppState()
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven"),
                env_reading(-5000.0, "StableDriven"),
                env_reading(-5000.0, "StableDriven"),
                env_reading(-5000.0, "StablePersistent"),
            ]
        )
        state.ppms_environment_controller = remote
        scan_runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        scan_runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}

        def fake_worker(*args, **kwargs):
            state.field_ownership.record_target(-5000.0)

        scan_runner.nested_scan_worker = fake_worker

        finished = []
        sink = mock.Mock()
        sink.on_macro_finished.side_effect = finished.append
        scan_active = [False]
        polls = []

        macro = MacroRunner(
            environment_controller=remote,
            executor=ImmediateExecutor(),
            macro_stop_event=state.macro_stop_event,
            is_closed=lambda: False,
            field_ready_fn=ppms_field_is_ready,
            stop_scan_fn=lambda: None,
            post_ui=lambda cb: cb(),
            field_ownership=state.field_ownership,
        )

        def start_scan():
            scan_active[0] = True
            return True

        commands = [
            (1, "FIELD", (5000.0, 100.0, 0, 1)),
            (2, "SCAN", ()),
            (3, "WAIT", (0.0,)),
        ]
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            macro.start(
                commands,
                sink,
                start_scan=start_scan,
                is_scan_running=lambda: scan_active[0],
                schedule_poll=lambda _ms, cb: polls.append(cb),
            )
            # Advance past line 1 (FIELD 5000) to line 2 (SCAN)
            while polls and not scan_active[0]:
                polls.pop(0)()
            # Macro is waiting for SCAN to finish; run the real scan runner now
            self.assertTrue(scan_active[0])
            scan_runner.run(self._request("Field"), sink=None)
            macro.scan_result = True
            scan_active[0] = False
            while polls:
                polls.pop(0)()

        self.assertEqual(len(finished), 1)
        self.assertTrue(finished[0].startswith("Macro completed."), finished[0])
        self.assertEqual(remote.field_calls[-1][0], -5000.0)
        self.assertEqual(remote.field_calls[-1][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_p1_new_field_command_after_scan_persistent_invalidates_prior_confirmation(self):
        state = PPMSAppState()
        state.zero_persist_pending = True
        remote = FakeRemote(
            [
                env_reading(1000.0, "StableDriven", 10.0, "Stable"),
                env_reading(0.0, "StablePersistent", 10.0, "Stable"),
                env_reading(0.0, "StablePersistent", 10.0, "Stable"),
                env_reading(0.0, "StablePersistent", 150.0, "Tracking"),
                env_reading(0.0, "StablePersistent", 300.0, "Stable"),
                env_reading(2500.0, "StableDriven", 300.0, "Stable"),
                env_reading(2500.0, "StableDriven", 300.0, "Stable"),
                env_reading(2500.0, "StablePersistent", 300.0, "Stable"),
            ]
        )
        state.ppms_environment_controller = remote
        scan_runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        scan_runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}
        scan_runner.nested_scan_worker = lambda *a, **k: state.field_ownership.record_target(1000.0)

        finished = []
        sink = mock.Mock()
        sink.on_macro_finished.side_effect = finished.append
        scan_active = [False]
        polls = []

        macro = MacroRunner(
            environment_controller=remote,
            executor=ImmediateExecutor(),
            macro_stop_event=state.macro_stop_event,
            is_closed=lambda: False,
            field_ready_fn=ppms_field_is_ready,
            stop_scan_fn=lambda: None,
            post_ui=lambda cb: cb(),
            field_ownership=state.field_ownership,
        )

        def start_scan():
            scan_active[0] = True
            return True

        commands = [
            (1, "SCAN", ()),
            (2, "FIELD", (2500.0, 100.0, 0, 1)),
        ]
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            macro.start(
                commands,
                sink,
                start_scan=start_scan,
                is_scan_running=lambda: scan_active[0],
                schedule_poll=lambda _ms, cb: polls.append(cb),
            )
            scan_runner.run(self._request("Field"), sink=None)
            macro.scan_result = True
            scan_active[0] = False
            while polls:
                polls.pop(0)()

        self.assertEqual(len(finished), 1)
        self.assertTrue(finished[0].startswith("Macro completed."), finished[0])
        self.assertEqual(remote.field_calls[-1][0], 2500.0)
        self.assertEqual(remote.field_calls[-1][3], PPMS_FIELD_END_MODE_PERSISTENT)

    def test_p1_app_shell_close_warns_when_persistent_fails_on_exit(self):
        from transport.ppms import app_shell as shell_mod

        shell = shell_mod.AppShell.__new__(shell_mod.AppShell)
        shell.closing = False
        shell.root = mock.Mock()
        shell.state = PPMSAppState()
        remote = FakeRemote([env_reading(1000.0, "MagnetFault")])
        shell.state.ppms_environment_controller = remote
        ui_done = threading.Event()
        ui_callbacks = []

        def post_ui(cb):
            ui_callbacks.append(cb)
            ui_done.set()

        shell.post_ui = post_ui
        shell.append_log = mock.Mock()
        shell.safe_close_hardware = lambda **kw: shell.state.safe_close(
            close_persist_timeout_s=0.0, **kw
        )

        with mock.patch.object(
            shell_mod.messagebox, "askyesno", side_effect=[True, False, True]
        ) as ask:
            shell.request_close()
            self.assertTrue(ui_done.wait(timeout=5.0))
            ui_callbacks.pop(0)()
            self.assertEqual(ask.call_count, 2)
            self.assertIn("Persistent not confirmed", ask.call_args_list[1].args[0])
            shell.root.destroy.assert_not_called()
            self.assertFalse(shell.closing)
            # PPMS must remain connected while user has not authorized forced disconnect
            self.assertTrue(remote.connected)
            self.assertEqual(remote.disconnect_calls, 0)

            # Second close attempt: user authorizes forced disconnect and exit
            ui_done.clear()
            shell.request_close()
            self.assertEqual(ask.call_count, 3)
            self.assertTrue(shell.state.forced_disconnect_authorized)
            self.assertEqual(remote.disconnect_calls, 0)
            shell.root.destroy.assert_called_once()

    def test_p1_timeout_forced_exit_does_not_block_on_held_controller_lock(self):
        import transport.ppms.state as state_mod
        from transport.ppms import app_shell as shell_mod
        from transport.ppms.controllers.environment import PPMSRemoteReadbackController

        state = PPMSAppState()
        controller = PPMSRemoteReadbackController(lambda _m: None)
        backend_stub = mock.Mock(connected=True)
        backend_stub.read_environment.return_value = env_reading(
            1000.0, "StableDriven"
        )
        controller.active = backend_stub
        state.ppms_environment_controller = controller

        lock_acquired = threading.Event()
        release_lock = threading.Event()

        def hung_command():
            with controller.lock:
                lock_acquired.set()
                release_lock.wait(timeout=5.0)

        state.ppms_executor.submit(hung_command)
        self.assertTrue(lock_acquired.wait(timeout=5.0))

        shell = shell_mod.AppShell.__new__(shell_mod.AppShell)
        shell.closing = False
        destroyed = threading.Event()
        shell.root = mock.Mock()
        shell.root.destroy.side_effect = destroyed.set
        shell.state = state
        shell.post_ui = lambda cb: cb()
        shell.append_log = mock.Mock()
        shell.safe_close_hardware = lambda **kw: state.safe_close(
            close_persist_timeout_s=0.0, **kw
        )

        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.05), \
             mock.patch.object(state_mod, "PPMS_CLOSE_DRAIN_TIMEOUT_S", 0.05), \
             mock.patch.object(
                 shell_mod.messagebox, "askyesno", return_value=True
             ) as ask:
            shell.request_close()
            # Window must destroy immediately even though controller.lock is still held
            self.assertTrue(destroyed.wait(timeout=2.0))
            self.assertEqual(ask.call_count, 2)
            self.assertTrue(state.forced_disconnect_authorized)
            backend_stub.disconnect.assert_not_called()

        # Releasing the lock allows the single shutdown worker to finish and disconnect once
        release_lock.set()
        self.assertTrue(state.wait_closed(timeout=5.0))
        backend_stub.disconnect.assert_called_once()

    def test_p1_safe_close_always_rereads_live_hardware_even_after_prior_release(self):
        from transport.ppms.engine.field_lifecycle import PPMSFieldReleaseResult

        state = PPMSAppState()
        # Historical confirmed Persistent from an earlier scan/macro
        state.field_ownership.record_release(
            PPMSFieldReleaseResult(
                outcome="confirmed_persistent",
                confirmed=True,
                command_sent=True,
                target_oe=0.0,
                measured_oe=0.0,
                field_status="StablePersistent",
                message="Field +0 Oe confirmed Persistent (+0 Oe)",
            )
        )
        # Hardware was subsequently driven to 3000 Oe (e.g., manual Set H)
        remote = FakeRemote(
            [
                env_reading(3000.0, "StableDriven"),
                env_reading(3000.0, "StablePersistent"),
            ]
        )
        state.ppms_environment_controller = remote
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            state.safe_close(close_persist_timeout_s=5.0)
        self.assertEqual(len(remote.field_calls), 1)
        self.assertEqual(remote.field_calls[0][0], 3000.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)
        self.assertEqual(remote.disconnect_calls, 1)

    def test_p1_safe_close_treats_invalid_none_readback_as_unconfirmed(self):
        state = PPMSAppState()
        state.scan_running = True
        state.active_scan_mode = "Field"
        remote = FakeRemote([{"field_oe": None, "field_status": "StableDriven"}])
        remote.read_environment = lambda: {"field_oe": None, "field_status": "StableDriven"}
        state.ppms_environment_controller = remote
        state.safe_close(
            close_persist_timeout_s=0.0,
            disconnect_on_unconfirmed_persistent=False,
        )
        self.assertIsNotNone(state.close_persistent_failure_message())
        self.assertTrue(remote.connected)
        self.assertEqual(remote.disconnect_calls, 0)

    def test_p1_app_shell_close_timeout_requires_user_confirmation(self):
        from transport.ppms import app_shell as shell_mod

        shell = shell_mod.AppShell.__new__(shell_mod.AppShell)
        shell.closing = False
        shell.root = mock.Mock()
        shell.state = PPMSAppState()
        remote = FakeRemote([env_reading(1000.0, "StableDriven")])
        shell.state.ppms_environment_controller = remote
        shell.state.closed = False
        shell.state.wait_closed = lambda timeout=None: False
        shell.state.wait_window_may_close = lambda timeout=None: True
        ui_done = threading.Event()
        ui_callbacks = []

        def post_ui(cb):
            ui_callbacks.append(cb)
            ui_done.set()

        shell.post_ui = post_ui
        shell.append_log = mock.Mock()

        def fake_close_hw(**_kw):
            shell.state.closed = True

        shell.safe_close_hardware = fake_close_hw

        with mock.patch.object(
            shell_mod.messagebox, "askyesno", side_effect=[True, False, True]
        ) as ask:
            shell.request_close()
            self.assertTrue(ui_done.wait(timeout=5.0))
            ui_callbacks.pop(0)()
            self.assertEqual(ask.call_count, 2)
            self.assertIn("shutdown not finished", ask.call_args_list[1].args[0])
            shell.root.destroy.assert_not_called()
            self.assertFalse(shell.closing)
            self.assertTrue(remote.connected)

            ui_done.clear()
            shell.request_close()
            self.assertEqual(ask.call_count, 3)
            self.assertTrue(shell.state.forced_disconnect_authorized)
            self.assertEqual(remote.disconnect_calls, 0)
            shell.root.destroy.assert_called_once()

    def test_p1_timeout_forced_exit_does_not_block_on_held_controller_lock(self):
        import transport.ppms.state as state_mod
        from transport.ppms import app_shell as shell_mod
        from transport.ppms.controllers.environment import PPMSRemoteReadbackController

        state = PPMSAppState()
        controller = PPMSRemoteReadbackController(lambda _m: None)
        backend_stub = mock.Mock(connected=True)
        backend_stub.read_environment.return_value = env_reading(
            1000.0, "StableDriven"
        )
        controller.active = backend_stub
        state.ppms_environment_controller = controller

        lock_acquired = threading.Event()
        release_lock = threading.Event()

        def hung_command():
            with controller.lock:
                lock_acquired.set()
                release_lock.wait(timeout=5.0)

        state.ppms_executor.submit(hung_command)
        self.assertTrue(lock_acquired.wait(timeout=5.0))

        shell = shell_mod.AppShell.__new__(shell_mod.AppShell)
        shell.closing = False
        destroyed = threading.Event()
        shell.root = mock.Mock()
        shell.root.destroy.side_effect = destroyed.set
        shell.state = state
        shell.post_ui = lambda cb: cb()
        shell.append_log = mock.Mock()
        shell.safe_close_hardware = lambda **kw: state.safe_close(
            close_persist_timeout_s=0.0, **kw
        )

        with mock.patch.object(state_mod, "PPMS_CLOSE_GIVE_UP_S", 0.05), \
             mock.patch.object(state_mod, "PPMS_CLOSE_DRAIN_TIMEOUT_S", 0.05), \
             mock.patch.object(
                 shell_mod.messagebox, "askyesno", return_value=True
             ) as ask:
            shell.request_close()
            # Window must destroy immediately even though controller.lock is still held
            self.assertTrue(destroyed.wait(timeout=2.0))
            self.assertEqual(ask.call_count, 2)
            self.assertTrue(state.forced_disconnect_authorized)
            backend_stub.disconnect.assert_not_called()

        # Releasing the lock allows the single shutdown worker to finish and disconnect once
        release_lock.set()
        self.assertTrue(state.wait_closed(timeout=5.0))
        backend_stub.disconnect.assert_called_once()

    def test_p1_300k_failure_after_zero_does_not_recommand_old_scan_field(self):
        state = PPMSAppState()
        state.zero_persist_pending = True
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven", 10.0, "Stable"),
                env_reading(0.0, "StablePersistent", 10.0, "Stable"),
                env_reading(0.0, "StablePersistent", 10.0, "Stable"),
            ]
        )
        remote.set_temp_error = RuntimeError("heater fault")
        state.ppms_environment_controller = remote
        runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}

        def fake_worker(*args, **kwargs):
            state.field_ownership.record_target(5000.0)

        runner.nested_scan_worker = fake_worker
        sink = mock.Mock()
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.run(self._request("Field"), sink=sink)

        self.assertEqual(len(remote.field_calls), 1)
        self.assertEqual(remote.field_calls[0][0], 0.0)
        self.assertEqual(remote.field_calls[0][3], PPMS_FIELD_END_MODE_PERSISTENT)
        self.assertEqual(sink.on_scan_finished.call_args.kwargs["outcome"], "error")

    def test_p1_persistent_failure_does_not_report_completed(self):
        state = PPMSAppState()
        remote = FakeRemote([env_reading(5000.0, "MagnetFault")])
        state.ppms_environment_controller = remote
        runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        runner._zero_outputs_after_scan = lambda sink=None: {"6221": "zeroed"}

        def fake_worker(*args, **kwargs):
            state.field_ownership.record_target(5000.0)
            state.scan_rows.append({"measured_field_oe": 5000.0})

        runner.nested_scan_worker = fake_worker
        sink = mock.Mock()
        runner.run(self._request("Field"), sink=sink)
        finished = sink.on_scan_finished.call_args.kwargs
        self.assertEqual(finished["outcome"], "error")
        self.assertEqual(len(state.scan_rows), 1)
        self.assertIn("Persistent", finished["status"])

    def test_p1_strict_stability_allowlist_rejects_unstable_and_waits(self):
        self.assertFalse(is_ppms_field_driven_stable("Unstable"))
        self.assertFalse(is_ppms_field_driven_stable("unstable"))
        self.assertTrue(is_ppms_field_driven_stable("StableDriven"))
        remote = FakeRemote(
            [
                env_reading(1500.0, "Unstable"),
                env_reading(2000.0, "StableDriven"),
                env_reading(2000.0, "StablePersistent"),
            ]
        )
        res = finalize_ppms_field_persistent(
            remote, intended_target_oe=2000.0, poll_interval_s=0.0
        )
        self.assertTrue(res.confirmed)
        self.assertEqual(len(remote.field_calls), 1)
        self.assertEqual(remote.field_calls[0][0], 2000.0)

    def test_p1_outputs_not_off_blocks_zero_and_300k_warmup(self):
        state = PPMSAppState()
        state.zero_persist_pending = True
        remote = FakeRemote(
            [
                env_reading(5000.0, "StableDriven", 10.0, "Stable"),
                env_reading(5000.0, "StablePersistent", 10.0, "Stable"),
            ]
        )
        state.ppms_environment_controller = remote
        runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        runner._zero_outputs_after_scan = lambda sink=None: {"6221": "FAILED: busy"}

        def fake_worker(*args, **kwargs):
            state.field_ownership.record_target(5000.0)

        runner.nested_scan_worker = fake_worker
        sink = mock.Mock()
        with mock.patch.object(lifecycle_mod.time, "sleep"):
            runner.run(self._request("Field"), sink=sink)
        self.assertEqual(remote.temp_calls, [])
        self.assertFalse(state.zero_persist_completed)
        self.assertEqual(sink.on_scan_finished.call_args.kwargs["outcome"], "error")
