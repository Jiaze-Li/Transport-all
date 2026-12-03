"""Regressions for unified PPMS temperature and field command defaults/validation."""

import unittest
from unittest import mock

from test_ppms_sr830_tc import build_ppms_panel
from transport.ppms.controllers.environment import PPMSRemoteReadbackController
from transport.ppms.engine.macro import MacroRunner
from transport.ppms.engine.planning import parse_ppms_macro
from transport.ppms.engine.runner import PPMSScanRunner
from transport.ppms.preview import PreviewEnvironmentController
from transport.ppms.protocol import (
    PPMS_FIELD_APPROACH_DEFAULT,
    PPMS_FIELD_APPROACH_DEFAULT_LABEL,
    PPMS_FIELD_END_MODE_DRIVEN,
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_MANUAL_END_MODE_DEFAULT_LABEL,
    PPMS_TEMPERATURE_APPROACH_DEFAULT,
    PPMS_TEMPERATURE_APPROACH_DEFAULT_LABEL,
)
from transport.ppms.state import PPMSAppState


class UnifiedEnvironmentCommandTests(unittest.TestCase):
    def test_newly_initialized_panel_selects_fast_settle_and_linear_defaults(self):
        panel, _ttk = build_ppms_panel()
        self.assertEqual(
            panel.ppms_temperature_approach_var.get(),
            PPMS_TEMPERATURE_APPROACH_DEFAULT_LABEL,
        )
        self.assertEqual(
            panel.ppms_field_approach_var.get(),
            PPMS_FIELD_APPROACH_DEFAULT_LABEL,
        )
        self.assertEqual(
            panel.ppms_field_mode_var.get(),
            PPMS_FIELD_MANUAL_END_MODE_DEFAULT_LABEL,
        )
        self.assertEqual(
            panel._ppms_temperature_approach_code(
                panel.ppms_temperature_approach_var.get()
            ),
            PPMS_TEMPERATURE_APPROACH_DEFAULT,
        )
        self.assertEqual(
            panel._ppms_field_approach_code(panel.ppms_field_approach_var.get()),
            PPMS_FIELD_APPROACH_DEFAULT,
        )
        self.assertEqual(
            panel._ppms_field_mode_code(panel.ppms_field_mode_var.get()),
            PPMS_FIELD_END_MODE_PERSISTENT,
        )

    def test_manual_set_temperature_field_and_zero_dispatch_shared_defaults(self):
        panel, _ttk = build_ppms_panel()
        remote = mock.Mock()
        remote.connected = True
        remote.backend = "QDInstrument remote"
        remote.set_temperature.return_value = {
            "temperature_k": 250.0,
            "temperature_status": "Tracking",
            "field_oe": 0.0,
            "field_status": "Persistent",
        }
        remote.set_field.return_value = {
            "temperature_k": 250.0,
            "temperature_status": "Stable",
            "field_oe": 1000.0,
            "field_status": "Persistent",
        }
        panel.state.ppms_environment_controller = remote
        panel.ppms_control_safety_var.set(True)
        panel.motor_service = mock.Mock(pending=False)
        panel.state.ppms_executor = mock.Mock()
        panel.state.ppms_executor.submit.side_effect = (
            lambda fn: mock.Mock(
                result=lambda: fn(),
                add_done_callback=lambda cb: cb(None),
            )
        )
        panel._apply_ppms_environment_readback = mock.Mock()
        panel._set_ppms_environment_ui = mock.Mock()

        panel.ppms_temperature_target_var.set("250")
        panel.ppms_temperature_rate_var.set("10")
        panel.set_ppms_temperature()
        remote.set_temperature.assert_called_once_with(250.0, 10.0, 0)

        panel.ppms_field_target_var.set("1000")
        panel.ppms_field_rate_var.set("100")
        panel.set_ppms_field()
        remote.set_field.assert_called_with(1000.0, 100.0, 0, 0)

        panel.zero_ppms_field()
        remote.set_field.assert_called_with(0.0, 100.0, 0, 0)

    def test_environment_controller_validates_before_delegating(self):
        env = PPMSRemoteReadbackController(lambda _msg: None)
        active = mock.Mock()
        active.connected = True
        active.set_temperature.return_value = {"temperature_k": 300.0}
        active.set_field.return_value = {"field_oe": 0.0}
        env.active = active

        env.set_temperature(300.0, 10.0, 0)
        active.set_temperature.assert_called_once_with(300.0, 10.0, 0)

        env.set_field(1000.0, 100.0, 0, 1)
        active.set_field.assert_called_once_with(1000.0, 100.0, 0, 1)

        active.reset_mock()
        for bad in (2, -1, 1.5, float("nan"), True, False):
            with self.subTest(bad_temp_approach=bad):
                with self.assertRaises(ValueError):
                    env.set_temperature(300.0, 10.0, bad)
        for bad in (3, -1, 1.5, float("inf"), True, False):
            with self.subTest(bad_field_approach=bad):
                with self.assertRaises(ValueError):
                    env.set_field(1000.0, 100.0, bad, 1)
        for bad_mode in (2, -1, 0.5, float("nan"), True, False):
            with self.subTest(bad_field_mode=bad_mode):
                with self.assertRaises(ValueError):
                    env.set_field(1000.0, 100.0, 0, bad_mode)
        active.set_temperature.assert_not_called()
        active.set_field.assert_not_called()

    def test_scan_nested_temperature_and_field_dispatch_shared_defaults(self):
        state = PPMSAppState()
        remote = mock.Mock()
        remote.connected = True
        readings = iter(
            [
                {
                    "temperature_k": 300.0,
                    "temperature_status": "Stable",
                    "field_oe": 0.0,
                    "field_status": "Holding",
                },
            ]
        )
        final_reading = {
            "temperature_k": 250.0,
            "temperature_status": "Stable",
            "field_oe": 0.0,
            "field_status": "Holding",
        }
        remote.read_environment.side_effect = lambda: next(readings, final_reading)
        state.ppms_environment_controller = remote
        runner = PPMSScanRunner(state, post_ui=lambda cb: cb())
        runner.field_scan_worker = mock.Mock()

        settings = {
            "scan_mode": "Temperature+Field",
            "nested": {"angle": (None,), "temperature": (250.0,)},
            "temperature_rate": 10.0,
            "temperature_delay_s": 0.0,
            "temperature_approach": PPMS_TEMPERATURE_APPROACH_DEFAULT,
            "current_rms_ma": 1.0,
            "active_lockins": (),
        }
        runner.nested_scan_worker(
            sequence=((1, 1, 1, 500.0),),
            rate=100.0,
            stable=0.0,
            approach=PPMS_FIELD_APPROACH_DEFAULT,
            settings=settings,
        )
        remote.set_temperature.assert_called_once_with(250.0, 10.0, 0)
        runner.field_scan_worker.assert_called_once()
        self.assertEqual(runner.field_scan_worker.call_args.args[3], 0)

    def test_macro_and_safe_close_consume_shared_defaults(self):
        commands = parse_ppms_macro("TEMP 250\nFIELD 500 100")
        env = mock.Mock()
        env.read_environment.return_value = {"temperature_k": 300.0}
        macro_runner = MacroRunner(
            environment_controller=env,
            executor=mock.Mock(),
            macro_stop_event=mock.Mock(is_set=lambda: False),
            is_closed=lambda: False,
            field_ready_fn=lambda *_a, **_kw: True,
            stop_scan_fn=lambda: None,
            post_ui=lambda cb: cb(),
        )
        macro_runner.execute_operation(commands[0][1], commands[0][2])
        env.set_temperature.assert_called_once_with(250.0, 10.0, 0)
        macro_runner.execute_operation(commands[1][1], commands[1][2])
        env.set_field.assert_called_once_with(500.0, 100.0, 0, 1)

        state = PPMSAppState()
        state.scan_running = True
        state.active_scan_mode = "Field"
        state.scan_field_zero_accepted = False
        close_remote = mock.Mock()
        close_remote.connected = True
        state.ppms_environment_controller = close_remote
        state.safe_close()
        close_remote.set_field.assert_called_once_with(
            0.0, 100.0, PPMS_FIELD_APPROACH_DEFAULT, PPMS_FIELD_END_MODE_PERSISTENT
        )

    def test_preview_mock_controller_logs_approach_and_rejects_invalid_codes(self):
        logs = []
        preview = PreviewEnvironmentController(logs.append)
        preview.connect("QDInstrument remote", "127.0.0.1", 11000)

        preview.set_temperature(250.0, 10.0, 0)
        preview.set_field(500.0, 100.0, 0, 0)

        self.assertTrue(
            any("approach 0: Fast settle" in entry for entry in logs),
            msg=f"Expected Fast settle log in {logs}",
        )
        self.assertTrue(
            any("approach 0: Linear, mode 0: Persistent" in entry for entry in logs),
            msg=f"Expected Linear log in {logs}",
        )
        with self.assertRaises(ValueError):
            preview.set_temperature(250.0, 10.0, 2)
        with self.assertRaises(ValueError):
            preview.set_field(500.0, 100.0, 1.5, 1)


if __name__ == "__main__":
    unittest.main()
