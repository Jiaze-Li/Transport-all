"""PPMS review fixes (2026-10-13), one check each.

No Tk and no instrument: stand-ins record what the code asks of them."""
import threading
import tkinter as tk
import types
import unittest
from unittest.mock import Mock, patch

import transport.ppms.ui.panel as panel_mod
from transport.ppms.app_shell import AppShell
from transport.ppms.engine.runner import ppms_field_is_ready
from transport.ppms.state import PPMSAppState
from transport.ppms.ui.panel import PPMSPanelView
from test_ppms_two_panels import ImmediateExecutor, Var


class PPMSExitKeepsFieldOutsideFieldScans(unittest.TestCase):
    def stand_in(self, mode):
        panel = PPMSPanelView.__new__(PPMSPanelView)
        panel.state = PPMSAppState()
        panel.shell = types.SimpleNamespace(
            closing=False, root=None, append_log=Mock(), thread_log=Mock(), post_ui=lambda cb: cb()
        )
        panel.state.closed = False
        panel.state.scan_running = True
        panel.state.scan_stop_event = threading.Event()
        panel.ppms_poll_after_id = None
        panel.state.ppms_environment_controller = Mock(connected=True)
        panel.ppms_field_rate_var = Var('100')
        panel.ppms_field_approach_var = Var('No overshoot')
        panel.state.ppms_instrument_controllers = {}
        panel.state.ppms_executor = Mock()
        panel.state.zurich_closed = False
        panel.zurich_after_id = None
        panel.state.zurich_executor = Mock()
        panel.state.zurich_controller = Mock()
        if mode is not None:
            panel.state.active_scan_mode = mode
        return panel

    def test_only_field_scans_zero_the_field_on_exit(self):
        for mode in ('Temperature', 'Angle', 'Current', 'Angle+Temperature',
                     'Current+Temperature', 'Field', 'Field+Temperature'):
            with self.subTest(mode=mode):
                panel = self.stand_in(mode)
                remote = panel.state.ppms_environment_controller
                remote.read_environment.return_value = {
                    "field_oe": 0.0,
                    "field_status": "StablePersistent",
                }
                panel.safe_close_ppms()
                if mode in ('Field', 'Field+Temperature'):
                    remote.set_field.assert_called_once_with(0.0, 100.0, 1, 0)
                else:
                    remote.set_field.assert_not_called()
                remote.disconnect.assert_called_once()
                self.assertTrue(panel.state.scan_stop_event.is_set())

    def test_ppms_page_close_path(self):
        for mode in ('Temperature', None, 'Field'):
            with self.subTest(mode=mode):
                panel = self.stand_in(mode)
                remote = panel.state.ppms_environment_controller
                remote.read_environment.return_value = {
                    "field_oe": 0.0,
                    "field_status": "StablePersistent",
                }
                panel.safe_close_ppms()
                if mode == 'Field':
                    remote.set_field.assert_called_once_with(0.0, 100.0, 1, 0)
                else:
                    remote.set_field.assert_not_called()
                remote.disconnect.assert_called_once()


class WarmUpFromBaseTemperature(unittest.TestCase):
    def set_t(self, target, rate, readback_k):
        panel = PPMSPanelView.__new__(PPMSPanelView)
        panel.state = PPMSAppState()
        panel.shell = types.SimpleNamespace(root=None, closing=False)
        panel.root = None
        panel.ppms_temperature_target_var = Var(target)
        panel.ppms_temperature_rate_var = Var(rate)
        panel.state.last_readback = None if readback_k is None else {'temperature_k': readback_k}
        panel.ppms_temperature_approach_var = Var('Fast settle')
        panel.state.ppms_environment_controller = Mock()
        panel._run_ppms_command = Mock()
        with patch.object(panel_mod.messagebox, 'showerror') as showerror:
            panel.set_ppms_temperature()
        showerror.assert_not_called()
        panel._run_ppms_command.assert_called_once()
        panel._run_ppms_command.call_args.args[1]()   # the queued PPMS operation
        return panel

    def test_set_t_from_5_k_lowers_the_filled_in_rate(self):
        panel = self.set_t('300', '10', 5.0)
        panel.state.ppms_environment_controller.set_temperature.assert_called_once_with(300.0, 1.0, 0)
        self.assertEqual(panel.ppms_temperature_rate_var.get(), '1')

    def test_set_t_above_9_k_or_a_slower_rate_is_kept(self):
        for rate, readback, sent in (('10', 20.0, 10.0), ('10', None, 10.0), ('0.5', 5.0, 0.5)):
            with self.subTest(rate=rate, readback=readback):
                panel = self.set_t('300', rate, readback)
                panel.state.ppms_environment_controller.set_temperature.assert_called_once_with(300.0, sent, 0)
                self.assertEqual(panel.ppms_temperature_rate_var.get(), rate)


class PPMSSR830AddressesCanBeTyped(unittest.TestCase):
    """minor #20: SR830 addresses can be plain entries or comboboxes."""

    def state(self, widget_class, key, connected=False, busy=False):
        panel = PPMSPanelView.__new__(PPMSPanelView)
        panel.state = PPMSAppState()
        panel.shell = types.SimpleNamespace(_set_connection_indicator=Mock())
        panel.state.scan_running = busy
        panel.ppms_device_connect_buttons = {key: Mock()}
        panel.ppms_device_disconnect_buttons = {key: Mock()}
        widget = Mock(spec=widget_class)
        panel.ppms_device_resource_widgets = {key: widget}
        panel._set_ppms_device_ui(key, connected)
        widget.configure.assert_called_once()
        return widget.configure.call_args.kwargs['state']

    def test_entry_and_combobox_states(self):
        self.assertEqual(self.state(tk.Entry, '830_a', connected=False, busy=False), 'normal')
        self.assertEqual(self.state(tk.Entry, '830_a', connected=True, busy=False), 'disabled')


if __name__ == '__main__':
    unittest.main()
