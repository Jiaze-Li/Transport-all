"""Offline range and nested-worker acceptance; no hardware or Tk window."""
import threading
import types
import unittest
from unittest.mock import Mock, patch
import transport.ppms.engine.motor as motor_mod
import transport.ppms.engine.runner as runner_mod
import transport.ppms.ui.panel as panel_mod
from transport.ppms.engine.planning import ppms_scan_axis
from transport.ppms.engine.errors import PPMSFieldScanError, PPMSLockinRangeError, PPMSMotorScanError
from transport.ppms.engine.runner import PPMS_FIRST_POINT_MAX_WINDOWS, PPMSScanRunner, format_voltage_range
from transport.ppms.protocol import ppms_scan_temperature_segments
from transport.ppms.state import PPMSAppState
from transport.ppms.ui.panel import PPMSPanelView
from transport.ppms.ui.theme import PPMS_HARMONIC_COLORS


class NestedTests(unittest.TestCase):
    def test_boundary_rate_rejection_retries_without_stopping(self):
        obj, motor, settings, events = self.harness()
        settings.update(scan_mode='Temperature', temperature_rate=10.,
                        nested=dict(angle=(26.,), temperature=(20., 30.)))
        original = obj.state.ppms_environment_controller.set_temperature
        calls = []
        def set_temperature(target, rate, approach):
            calls.append((target, rate))
            if len(calls) == 1:
                raise ValueError('PPMS1 temperature ramp rate must not exceed 1 K/min in the 5–10 K range')
            return original(target, rate, approach)
        obj.state.ppms_environment_controller.set_temperature = set_temperature
        self.run_worker(obj, motor, settings)
        self.assertEqual(calls, [(20., 10.), (20., 1.), (20., 10.), (30., 10.)])
        self.assertEqual(len([e for e in events if e[0] == 'plane']), 2)
        self.assertFalse(any(e[0] in ('zero', 'off') for e in events))

    def test_scan_temperature_segments(self):
        for current, target, expected in (
            (20, 5, [(9.1, 8.), (5., 1.)]),
            (5, 20, [(20., 1.)]),
            (9, 6, [(6., 1.)]),
            (10, 5, [(9.1, 8.), (5., 1.)]),
            (9, 9, [(9., 1.)]),
            (9.01, 10, [(10., 8.)]),
            (20, 10, [(10., 8.)]),
            (5, 10, [(10., 1.)]),
        ):
            self.assertEqual(ppms_scan_temperature_segments(current, target, 8), expected)
        # A typed rate under 1 K/min is kept below 9 K too: min(rate, 1),
        # never raised to 1 (review, 2026-10-18).
        for current, target, expected in (
            (20, 5, [(9.1, .5), (5., .5)]),
            (5, 20, [(20., .5)]),
            (20, 10, [(10., .5)]),
        ):
            self.assertEqual(ppms_scan_temperature_segments(current, target, .5), expected)
        self.assertEqual(
            ppms_scan_temperature_segments(20, 5, 20),
            [(9.1, 20.), (5., 1.)],
        )
        with self.assertRaises(ValueError):
            ppms_scan_temperature_segments(20, 5, 21)

    def test_nested_scan_sends_boundary_before_low_temperature(self):
        obj, motor, settings, events = self.harness()
        settings.update(scan_mode='Temperature', temperature_rate=8.,
                        nested=dict(angle=(26.,), temperature=(5., 20.)))
        calls = []
        original = obj.state.ppms_environment_controller.set_temperature
        def set_temperature(target, rate, approach):
            calls.append((target, rate))
            return original(target, rate, approach)
        obj.state.ppms_environment_controller.set_temperature = set_temperature
        self.run_worker(obj, motor, settings)
        # Above 9 K the warm-up returns to the typed 8 K/min, not to a fixed
        # 10 K/min (review, 2026-10-18).
        self.assertEqual(calls, [(9.1, 8.), (5., 1.), (20., 1.), (20., 8.)])

    def test_field_axis_units_threshold_and_raw_values_unchanged(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.ppms_harmonic_canvases = {(o, c): object() for o in ("830_a", "830_b") for c in ("x", "y", "theta", "r")}
        obj.ppms_lockin_selection = {
            "830_a": types.SimpleNamespace(get=lambda: True),
            "830_b": types.SimpleNamespace(get=lambda: True),
            "zurich": types.SimpleNamespace(get=lambda: False),
        }
        obj.ppms_transport_harmonic_a_var = types.SimpleNamespace(get=lambda: 1)
        obj.ppms_transport_harmonic_b_var = types.SimpleNamespace(get=lambda: 2)
        obj.state.ppms_instrument_controllers = {
            "830_a": types.SimpleNamespace(connected=True, resource_name="GPIB0::8::INSTR"),
            "830_b": types.SimpleNamespace(connected=True, resource_name="GPIB0::10::INSTR"),
        }
        obj.ppms_plot_addresses = {"830_a": 8, "830_b": 10}
        obj.ppms_plot_axis = "field"
        # Oe at every size, like the field boxes (user, 2026-12-12).
        for field, unit, expected in ((999, "Oe", 999), (1000, "Oe", 1000),
                                      (-1000, "Oe", -1000), (-30000, "Oe", -30000), (10, "Oe", 10)):
            row = {"measured_field_oe": field, "sr830_8_harmonic": 1, "sr830_10_harmonic": 2}
            for address in (8, 10):
                row.update({f"sr830_{address}_{suffix}": 1 for suffix in ("x_v", "y_v", "theta_deg", "r_v")})
            obj.state.scan_rows = [row]
            calls = []
            with patch.object(panel_mod, "draw_nonlocal_series", side_effect=lambda *args, **kwargs: calls.append(args)):
                obj._redraw_ppms_transport_plot()
            self.assertEqual(len(calls), 8)
            for call in calls:
                self.assertEqual(call[2], f"Measured magnetic field ({unit})")
                self.assertAlmostEqual(next(iter(call[1].values()))[0][0], expected)
            self.assertEqual(row["measured_field_oe"], field)

    def test_eight_plot_channels_are_separate(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.ppms_harmonic_canvases = {(o, c): object() for o in ("830_a", "830_b") for c in ("x", "y", "theta", "r")}
        obj.ppms_lockin_selection = {
            "830_a": types.SimpleNamespace(get=lambda: True),
            "830_b": types.SimpleNamespace(get=lambda: True),
            "zurich": types.SimpleNamespace(get=lambda: False),
        }
        obj.ppms_transport_harmonic_a_var = types.SimpleNamespace(get=lambda: 2)
        obj.ppms_transport_harmonic_b_var = types.SimpleNamespace(get=lambda: 3)
        obj.state.ppms_instrument_controllers = {
            "830_a": types.SimpleNamespace(connected=True, resource_name="GPIB0::9::INSTR"),
            "830_b": types.SimpleNamespace(connected=True, resource_name="GPIB0::8::INSTR"),
        }
        obj.ppms_plot_addresses = {"830_a": 9, "830_b": 8}
        obj.ppms_plot_axis = "current"
        obj.state.scan_rows = [dict(sr830_8_r_v=0, sr830_9_r_v=0, sr830_8_harmonic=3, sr830_9_harmonic=2,
            sr830_8_theta_deg=45, sr830_9_theta_deg=-30,
            sr830_8_x_v=1, sr830_8_y_v=2, sr830_9_x_v=3, sr830_9_y_v=4,
            **{"6221_current_rms_ma": .01})]
        calls = []
        styles = []
        with patch.object(panel_mod, "draw_nonlocal_series", side_effect=lambda *args, **kwargs: (calls.append(args), styles.append(kwargs))):
            obj._redraw_ppms_transport_plot()
        self.assertEqual(len(calls), 8)
        self.assertEqual([s["auto_voltage_unit"] for s in styles], [True, True, False, True]*2)
        self.assertTrue(all(style["show_legend"] is False for style in styles))
        for call, expected in zip(calls, (3, 4, -30, 0, 1, 2, 45, 0)):
            self.assertEqual(len(call[1]), 1)
            self.assertEqual(next(iter(call[1].values())), [(.01, expected)])

    def test_plot_axes_and_grouping(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.ppms_transport_canvas = object()
        obj.ppms_harmonic_canvases = {("830_a", "x"): object(), ("830_a", "y"): object()}
        obj.ppms_lockin_selection = {
            "830_a": types.SimpleNamespace(get=lambda: True),
            "zurich": types.SimpleNamespace(get=lambda: False),
        }
        obj.ppms_transport_harmonic_a_var = types.SimpleNamespace(get=lambda: 1)
        obj.state.ppms_instrument_controllers = {
            "830_a": types.SimpleNamespace(connected=True, resource_name="GPIB0::8::INSTR")
        }
        obj.ppms_plot_angle_range = None
        obj.ppms_plot_addresses = {'830_a': 8}
        obj.state.scan_rows = [dict(sr830_8_r_v=1, sr830_8_x_v=2,
            sr830_8_y_v=3, sr830_8_harmonic=1, measured_field_oe=10, temperature_k=300+i,
            measured_angle_deg=20+i, angle_index=1, temperature_index=i+1)
            for i in range(2)]
        captured = []
        with patch.object(
            panel_mod,
            "draw_nonlocal_series",
            side_effect=lambda *args, **kwargs: captured.append(args),
        ):
            for axis, expected, count in (("field", 10, 2), ("temperature", 300, 1), ("angle", 20, 2)):
                obj.ppms_plot_axis = axis
                obj._redraw_ppms_transport_plot()
                series = captured[-1][1]
                self.assertEqual(len(series), count)
                self.assertEqual(next(iter(series.values()))[0][0], expected)

    def test_idle_reads_reference_not_xy(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.shell = types.SimpleNamespace(closing=False)
        obj.runner = PPMSScanRunner(obj.state, post_ui=lambda cb: None)
        obj.state.ppms_environment_controller = types.SimpleNamespace(backend="fake", read_environment=lambda: {})
        obj.state.ppms_instrument_controllers = {k: types.SimpleNamespace(connected=True) for k in ("830_a", "830_b")}
        obj._read_ppms_current_display = lambda: "OFF / 0 mA"
        obj.runner._autorange_sr830 = lambda *args: 0.
        commands = []
        def query(key, command, count):
            commands.append(command)
            return (13.7,) if command == "FREQ?" else (8 if key == "830_b" else 0,)
        obj.runner.query_numbers = query
        result = obj._read_ppms_live()
        self.assertEqual(result["current_display"], "OFF / 0 mA")
        self.assertIn("LOCK", result["lockin_reference"]["830_a"])
        self.assertIn("WARNING", result["lockin_reference"]["830_b"])
        self.assertTrue(all(c in ("FREQ?", "LIAS?", "OUTP? 3") for c in commands))

    def test_angle_temperature_plot_does_not_join_temperature_groups(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.ppms_transport_canvas = object()
        obj.ppms_harmonic_canvases = {("830_a", "x"): object(), ("830_a", "y"): object()}
        obj.ppms_lockin_selection = {
            "830_a": types.SimpleNamespace(get=lambda: True),
            "zurich": types.SimpleNamespace(get=lambda: False),
        }
        obj.ppms_transport_harmonic_a_var = types.SimpleNamespace(get=lambda: 1)
        obj.state.ppms_instrument_controllers = {
            "830_a": types.SimpleNamespace(connected=True, resource_name="GPIB0::8::INSTR")
        }
        obj.ppms_plot_axis = 'angle'
        obj.state.active_scan_mode = 'Angle+Temperature'
        obj.ppms_plot_addresses = {'830_a': 8}
        obj.state.scan_rows = [dict(sr830_8_r_v=2, sr830_8_x_v=1, sr830_8_y_v=2, sr830_8_harmonic=1,
            measured_angle_deg=angle, temperature_index=ti, target_temperature_k=temp)
            for ti, temp in ((1, 300), (2, 290)) for angle in (-5, 0)]
        # The scan's angles, kept at Start: the x axis spans them (user,
        # 2026-11-15).
        obj.ppms_plot_angle_range = (-5, 355)
        calls, options = [], []
        with patch.object(
            panel_mod,
            "draw_nonlocal_series",
            side_effect=lambda *args, **kwargs: (calls.append(args), options.append(kwargs)),
        ):
            obj._redraw_ppms_transport_plot()
        series = calls[-1][1]
        self.assertEqual(options[-1].get("angle_x_range"), (-5, 355))
        self.assertEqual(len(calls[-2][1]) + len(calls[-1][1]), 4)  # Two temperatures, X/Y each.
        for s in (calls[-2][1], calls[-1][1]):
            self.assertTrue(all(len(points) == 2 for points in s.values()))
        self.assertTrue(any('300 K' in name for name in series))
        self.assertTrue(any('290 K' in name for name in series))

    def test_idle_autorange_requires_successful_current_setting(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.shell = types.SimpleNamespace(closing=False)
        obj.runner = PPMSScanRunner(obj.state, post_ui=lambda cb: None)
        obj.state.ppms_environment_controller = types.SimpleNamespace(backend="fake", read_environment=lambda: {})
        # Idle ranging runs under the SR830's lock (user, 2026-10-14).
        obj.state.ppms_instrument_controllers = {k: types.SimpleNamespace(connected=True, lock=threading.RLock())
                                                 for k in ("830_a", "830_b")}
        obj._read_ppms_current_display = lambda: "ON / 1 mA"
        obj._read_ppms_cryogen_display = lambda: {}
        calls = []
        obj.runner._autorange_sr830 = lambda *args, **kwargs: (calls.append(args) or 5.)
        # Without a successful PPMS current setting, a clean lock-in is never re-ranged ...
        obj.runner.query_numbers = lambda k, c, n: (317.3 if c == 'FREQ?' else 0,)
        with patch.object(panel_mod.time, 'monotonic', return_value=100.):
            obj._read_ppms_live()
        self.assertEqual(len(calls), 0)
        # ... but an overload report always ranges up, whatever set the current.
        obj.runner.query_numbers = lambda k, c, n: (317.3 if c == 'FREQ?' else 6,)
        with patch.object(panel_mod.time, 'monotonic', return_value=100.):
            result = obj._read_ppms_live()
        self.assertEqual(len(calls), 2)
        self.assertIn('OVERLOAD', result['lockin_reference']['830_a'])
        self.assertIn('autorange', result['lockin_reference']['830_b'])
        # The idle poll never ranges during a scan: the scan worker owns the lock-ins then.
        obj.state.scan_running = True
        with patch.object(panel_mod.time, 'monotonic', return_value=200.):
            obj._read_ppms_live()
        self.assertEqual(len(calls), 2)

    def test_range_direction_endpoint(self):
        self.assertEqual(ppms_scan_axis(0, 2.5, 1), (0., 1., 2., 2.5))
        self.assertEqual(ppms_scan_axis(2, 0, 1), (2., 1., 0.))
        self.assertEqual(ppms_scan_axis(2, 2, 1), (2.,))
        for args in ((0, 1, 0), (0, float('nan'), 1), (0, 1e9, 1)):
            with self.assertRaises(ValueError):
                ppms_scan_axis(*args)

    def harness(self):
        obj = PPMSPanelView.__new__(PPMSPanelView)
        obj.state = PPMSAppState()
        obj.shell = types.SimpleNamespace(closing=False, post_ui=lambda callback: callback(), thread_log=lambda text: None)
        obj._apply_ppms_environment_readback = lambda _data: None
        obj.ppms_angle_live_var = types.SimpleNamespace(set=lambda value: None)
        obj.on_status = lambda _text: None
        state = dict(angle=26., field=0., temp=300.)
        events = []
        remote = types.SimpleNamespace(active=state)
        remote.set_field = lambda target, *args: (state.update(field=target), events.append(('field', target)))
        remote.set_temperature = lambda target, *args: state.update(temp=target)
        obj.state.ppms_environment_controller = remote
        read_live = lambda: dict(field_oe=state['field'], temperature_k=state['temp'], field_status='StableDriven', temperature_status='Stable')
        obj.runner = PPMSScanRunner(obj.state, post_ui=lambda callback: callback(), read_live_fn=read_live)
        # read_back: the PPMS scans read OUTP? back after the off (2026-10-18).
        obj.runner._stop_transport_source = lambda **_options: events.append(('off',))
        obj.runner.configure_transport_scan = lambda config, sink=None: events.append(('configure', config['current_rms_ma']))
        obj.runner.update_transport_current = lambda config: events.append(('amplitude', config['current_rms_ma']))
        obj.runner._zero_field_after_interrupted_scan = lambda *args, **kwargs: events.append(('zero',))
        obj.runner.field_scan_worker = lambda *args, **kwargs: events.append(('plane', state['angle'], state['temp']))
        class Motor:
            def __init__(self, _): pass
            def read(self): return {'angle_deg': state['angle'], 'status': 'AtTarget'}
            def move_and_verify(self, target, slowdown, cancelled, index_target=None):
                if cancelled(): raise RuntimeError('cancelled')
                self_read = state['angle']
                assert abs(target-self_read) <= 1
                state['angle'] = target
                events.append(('move', target))
        settings = dict(nested=dict(angle=(26., 27.), temperature=(300., 301.)), slowdown=14,
                        temperature_rate=1., temperature_approach=1, current_rms_ma=.001)
        return obj, Motor, settings, events

    def run_worker(self, obj, motor, settings):
        clock = iter(range(10000))
        with patch.object(runner_mod, 'PPMSMotorDebug', motor), patch.object(runner_mod.time, 'monotonic', lambda: next(clock)):
            obj.runner.nested_scan_worker([(1,1,1,0.)], 100., 0., 1, settings, sink=obj)

    def test_current_scan_applies_each_current(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300.,)), currents=(.001, .002, .003), scan_mode="Current")
        applied = []
        obj.runner.field_scan_worker = lambda seq, rate, stable, approach, config, sink=None: applied.append(config["current_rms_ma"])
        self.run_worker(obj, motor, settings)
        self.assertEqual(applied, [.001, .002, .003])
        self.assertEqual([e for e in events if e[0] == 'configure'], [('configure', .001)])
        self.assertEqual([e for e in events if e[0] == 'amplitude'], [('amplitude', .002), ('amplitude', .003)])
        self.assertNotIn(('off',), events)

    def test_temperature_outer_current_order_and_amplitudes(self):
        obj, motor, settings, events = self.harness()
        settings.update(scan_mode='Current+Temperature', nested=dict(angle=(26.,), temperature=(300., 295.)),
                        currents=(1., 2., 3.))
        applied = []
        def sample(seq, rate, stable, approach, config, sink=None):
            context = obj.state.scan_context
            current = config['current_rms_ma']
            self.assertAlmostEqual(config['peak_a'], current * 1e-3 * 2**.5)
            applied.append((context['temperature_index'], context['target_temperature_k'], current))
        obj.runner.field_scan_worker = sample
        self.run_worker(obj, motor, settings)
        self.assertEqual(applied, [(ti, temp, current) for ti, temp in ((1, 300.), (2, 295.))
                                   for current in (1., 2., 3.)])
        self.assertNotIn(('off',), events)
        self.assertNotIn(('zero',), events)
        self.assertEqual(len([e for e in events if e[0] == 'configure']), 1)
        self.assertEqual(len([e for e in events if e[0] == 'amplitude']), 5)

    def test_angle_scan_configures_once_and_keeps_source_between_points(self):
        obj, motor, settings, events = self.harness()
        settings['scan_mode'] = 'Angle'
        obj.runner.configure_transport_scan = lambda config, sink=None: events.append(('configure',))
        def point(seq, rate, stable, approach, config, sink=None):
            self.assertTrue(config['keep_source_between_angles'])
            self.assertNotIn(('off',), events)
            events.append(('point',))
        obj.runner.field_scan_worker = point
        self.run_worker(obj, motor, settings)
        self.assertEqual(events.count(('configure',)), 1)
        self.assertEqual(events.count(('point',)), 4)
        self.assertEqual(events.count(('off',)), 0)  # Keep final bias after completion.

    def test_all_scan_modes_accept_near_temperature(self):
        for mode in ('Temperature', 'Field', 'Angle', 'Current', 'Field+Temperature', 'Angle+Temperature'):
            with self.subTest(mode=mode):
                obj, motor, settings, events = self.harness()
                settings['scan_mode'] = mode
                obj.runner.configure_transport_scan = lambda config, sink=None: None
                read = obj.runner._read_live_override
                obj.runner._read_live_override = lambda: dict(read(), temperature_status='Near')
                self.run_worker(obj, motor, settings)
                self.assertEqual(len([e for e in events if e[0] == 'plane']), 4)

    def test_non_field_modes_skip_field_readiness(self):
        for mode in ('Temperature', 'Angle', 'Current', 'Angle+Temperature', 'Current+Temperature'):
            with self.subTest(mode=mode):
                obj, motor, settings, events = self.harness()
                settings['scan_mode'] = mode
                obj.runner.configure_transport_scan = lambda config, sink=None: None
                def forbidden(*args, **kwargs):
                    raise AssertionError('non-field scan must not check field readiness')
                obj.state.ppms_environment_controller.set_field = forbidden
                with patch.object(runner_mod, 'ppms_field_is_ready', forbidden):
                    read = obj.runner._read_live_override
                    obj.runner._read_live_override = lambda: dict(read(), field_oe=999., field_status='Charging')
                    self.run_worker(obj, motor, settings)
                self.assertEqual(len([e for e in events if e[0] == 'plane']), 4)

    def test_inner_non_field_worker_never_sets_magnet(self):
        for mode in ('Temperature', 'Angle', 'Current', 'Angle+Temperature', 'Current+Temperature'):
            obj, motor, settings, events = self.harness()
            settings['scan_mode'] = mode
            obj.state.last_readback = None
            obj.runner.configure_transport_scan = lambda config, sink=None: None
            def forbidden(*args):
                raise AssertionError('must preserve Persistent magnet state')
            obj.state.ppms_environment_controller.set_field = forbidden
            def read_and_stop():
                obj.state.scan_stop_event.set()
                return dict(field_oe=60000., field_status='Persistent')
            obj.runner._read_live_override = read_and_stop
            obj.state.scan_preserve_on_stop = True
            obj.runner.field_scan_worker([(1, 1, 1, 0.)], 100., 0., 1, settings, sink=obj)
            self.assertFalse(any(e[0] in ('field', 'zero') for e in events))

    def test_temperature_outer_angle_order_and_context(self):
        obj, motor, settings, events = self.harness()
        settings['scan_mode'] = 'Angle+Temperature'
        obj.runner.configure_transport_scan = lambda config, sink=None: events.append(('configure',))
        remote = obj.state.ppms_environment_controller
        set_temperature = remote.set_temperature
        remote.set_temperature = lambda target, *args: (set_temperature(target, *args), events.append(('temperature', target)))
        contexts = []
        point = obj.runner.field_scan_worker
        def sample(*args, **kwargs):
            self.assertTrue(args[-1]['keep_source_between_angles'])
            contexts.append(dict(obj.state.scan_context))
            point(*args, **kwargs)
        obj.runner.field_scan_worker = sample
        self.run_worker(obj, motor, settings)
        self.assertEqual([e for e in events if e[0] in ('temperature', 'plane')], [
            ('temperature', 300.), ('plane', 26., 300.), ('plane', 27., 300.),
            ('temperature', 301.), ('plane', 26., 301.), ('plane', 27., 301.)])
        self.assertEqual([(c['temperature_index'], c['angle_index']) for c in contexts],
                         [(1, 1), (1, 2), (2, 1), (2, 2)])
        self.assertEqual(events.count(('configure',)), 1)
        self.assertEqual(events.count(('off',)), 0)

    def test_lockin_range_failure_preserves_source_through_both_workers(self):
        obj, motor, settings, events = self.harness()
        obj.state.last_readback = None
        def fail(config, sink=None):
            raise PPMSLockinRangeError('OVERLOAD')
        obj.runner.configure_transport_scan = fail
        obj.runner.field_scan_worker = types.MethodType(PPMSScanRunner.field_scan_worker, obj.runner)
        with self.assertRaises(PPMSLockinRangeError):
            self.run_worker(obj, motor, settings)
        self.assertNotIn(('off',), events)
        self.assertNotIn(('zero',), events)

    def test_motor_timeout_does_not_zero_field(self):
        obj, motor, settings, events = self.harness()
        def timeout(*args, **kwargs):
            raise RuntimeError('AtIndexSwitch timeout')
        with patch.object(motor, 'move_and_verify', timeout):
            with self.assertRaises(PPMSMotorScanError):
                self.run_worker(obj, motor, settings)
        self.assertNotIn(('zero',), events)
        self.assertIn(('off',), events)

    def test_recovery_at_final_angle_skips_remaining_intermediate_moves(self):
        obj, motor, settings, events = self.harness()
        settings['nested'] = dict(angle=(350.,), temperature=(300.,))
        calls = []
        def recover(self, target, slowdown, cancelled, index_target=None):
            calls.append((target, index_target))
            return dict(angle_deg=index_target, status='AtTarget')
        with patch.object(motor, 'move_and_verify', recover):
            self.run_worker(obj, motor, settings)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 350.)

    def test_inner_motor_error_does_not_zero_field_in_either_worker(self):
        obj, motor, settings, events = self.harness()
        obj.state.last_readback = None
        def fail(config, sink=None):
            raise PPMSMotorScanError('angle readback failed')
        obj.runner.configure_transport_scan = fail
        obj.runner.field_scan_worker = types.MethodType(PPMSScanRunner.field_scan_worker, obj.runner)
        with self.assertRaises(PPMSMotorScanError):
            self.run_worker(obj, motor, settings)
        self.assertNotIn(('zero',), events)
        self.assertIn(('off',), events)

    def test_temperature_wait_does_not_close_current(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300.,)), scan_mode="Field")
        read = obj.runner._read_live_override
        def check_wait():
            self.assertNotIn(('off',), events)
            return read()
        obj.runner._read_live_override = check_wait
        self.run_worker(obj, motor, settings)
        self.assertNotIn(('off',), events)

    def test_angle_outer_temperature_middle(self):
        obj, motor, settings, events = self.harness()
        self.run_worker(obj, motor, settings)
        self.assertEqual([e for e in events if e[0]=='plane'], [('plane',26.,300.),('plane',26.,301.),('plane',27.,300.),('plane',27.,301.)])
        self.assertNotIn(('off',), events)

    def test_temperature_outer_repeats_full_field_sequence(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300., 295., 290.)),
                        currents=(.001,), scan_mode="Field+Temperature")
        sequence = ((1, 1, 3, -100.), (1, 2, 3, 0.), (1, 3, 3, 100.))
        captured = []
        def capture(seq, rate, stable, approach, config, sink=None):
            context = dict(obj.state.scan_context)
            for point in seq:
                captured.append((context['temperature_index'], context['target_temperature_k'], point[3]))
        obj.runner.field_scan_worker = capture
        clock = iter(range(10000))
        with patch.object(runner_mod, 'PPMSMotorDebug', motor), patch.object(runner_mod.time, 'monotonic', lambda: next(clock)):
            obj.runner.nested_scan_worker(sequence, 100., 0., 1, settings, sink=obj)
        self.assertEqual(captured, [(i, t, b) for i, t in enumerate((300,295,290), 1) for b in (-100,0,100)])
        self.assertNotIn(('off',), events)

    def recording_stop(self, obj, events, stop_on_delay=False):
        """The scan's stop event, recording each wait of a second or more
        (the Wait s delay; the readback polls wait 0.5 s)."""
        class Stop(threading.Event):
            def wait(inner, timeout=None):
                if timeout is not None and timeout >= 1:
                    events.append(('delay', timeout))
                    if stop_on_delay:
                        inner.set()
                        return True
                return False
        obj.state.scan_stop_event = Stop()

    def wait_order(self, obj, motor, settings, events, start_k=300., passes=1):
        """Run the scan (``passes`` times on one runner, as the harmonic
        passes do) from ``start_k`` and return its temperature sets, waits
        and field sweeps in order."""
        obj.state.ppms_environment_controller.active['temp'] = start_k
        self.recording_stop(obj, events)
        set_temperature = obj.state.ppms_environment_controller.set_temperature
        obj.state.ppms_environment_controller.set_temperature = lambda target, *args: (
            set_temperature(target, *args), events.append(('temperature', target)))
        for _ in range(passes):
            self.run_worker(obj, motor, settings)
        return [e for e in events if e[0] in ('temperature', 'delay', 'plane')]

    def test_field_temperature_waits_after_each_temperature_change(self):
        """User, 2026-11-23: "Add a time input in the PPMS Field+Temperature
        scan mode which delay the time after reach the temperature". User,
        2026-12-12: "改成如果变了温度，才hold，原理是变温后要过一段时间让
        chamber温度均匀": Wait s only after the temperature changed."""
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300., 295.)), currents=(.001,),
                        scan_mode="Field+Temperature", temperature_delay_s=120.0)
        logged = []
        obj.shell.thread_log = logged.append
        obj.thread_log = logged.append
        # Already at 300 K: no wait there; 295 K is a change and waits.
        order = self.wait_order(obj, motor, settings, events)
        self.assertEqual(order, [('temperature', 300.), ('plane', 26., 300.),
                                 ('temperature', 295.), ('delay', 120.0), ('plane', 26., 295.)])
        self.assertIn("Temperature 300 K unchanged; no wait before the scan at it", logged)
        self.assertIn("Temperature 295 K reached; waiting 120 s before the scan at it", logged)
        # No wait without the box (and in every other mode).
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(310., 300.)), currents=(.001,), scan_mode="Field+Temperature")
        self.assertNotIn('delay', [e[0] for e in self.wait_order(obj, motor, settings, events)])

    def test_first_temperature_waits_only_when_the_chamber_must_change(self):
        for start_k, waits in ((310., True), (300.4, False), (299.6, False), (299.4, True), (300.6, True)):
            obj, motor, settings, events = self.harness()
            settings.update(nested=dict(angle=(26.,), temperature=(300.,)), currents=(.001,),
                            scan_mode="Field+Temperature", temperature_delay_s=60.0)
            order = self.wait_order(obj, motor, settings, events, start_k=start_k)
            self.assertEqual(('delay', 60.0) in order, waits, start_k)

    def test_any_new_setpoint_waits_however_small(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300., 300.05, 300.05)), currents=(.001,),
                        scan_mode="Field+Temperature", temperature_delay_s=60.0)
        order = self.wait_order(obj, motor, settings, events)
        self.assertEqual(order, [('temperature', 300.), ('plane', 26., 300.),
                                 ('temperature', 300.05), ('delay', 60.0), ('plane', 26., 300.05),
                                 ('temperature', 300.05), ('plane', 26., 300.05)])

    def test_repeated_passes_wait_only_where_the_temperature_changes(self):
        # One temperature: only the first pass waits (the ramp from 310 K).
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300.,)), currents=(.001,),
                        scan_mode="Field+Temperature", temperature_delay_s=60.0)
        order = self.wait_order(obj, motor, settings, events, start_k=310., passes=2)
        self.assertEqual([e for e in order if e[0] == 'delay'], [('delay', 60.0)])
        # Two temperatures: the second pass goes back from 295 K to 300 K.
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300., 295.)), currents=(.001,),
                        scan_mode="Field+Temperature", temperature_delay_s=60.0)
        order = self.wait_order(obj, motor, settings, events, passes=2)
        self.assertEqual([e[0] for e in order],
                         ['temperature', 'plane', 'temperature', 'delay', 'plane',
                          'temperature', 'delay', 'plane', 'temperature', 'delay', 'plane'])

    def test_angle_temperature_waits_once_per_temperature_change(self):
        obj, motor, settings, events = self.harness()
        settings.update(scan_mode="Angle+Temperature", temperature_delay_s=60.0,
                        nested=dict(angle=(26., 27.), temperature=(300., 301.)))
        order = self.wait_order(obj, motor, settings, events)
        self.assertEqual(order, [('temperature', 300.), ('plane', 26., 300.), ('plane', 27., 300.),
                                 ('temperature', 301.), ('delay', 60.0), ('plane', 26., 301.),
                                 ('plane', 27., 301.)])

    def test_a_new_run_forgets_the_last_temperature(self):
        obj, _motor, _settings, _events = self.harness()
        self.assertIsNone(obj.runner._temperature_held_at)
        obj.runner._temperature_held_at = 295.
        seen = []

        class Started(Exception):
            pass

        def reset_for_run(_owner):
            seen.append(obj.runner._temperature_held_at)
            raise Started

        obj.state.field_ownership.reset_for_run = reset_for_run
        with self.assertRaises(Started):
            obj.runner.run(types.SimpleNamespace())
        self.assertEqual(seen, [None])

    def test_stop_during_the_wait_after_a_temperature(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300., 295.)), currents=(.001,),
                        scan_mode="Field+Temperature", temperature_delay_s=120.0)
        # From 310 K, so the first temperature is a change and waits.
        obj.state.ppms_environment_controller.active['temp'] = 310.
        self.recording_stop(obj, events, stop_on_delay=True)
        from transport.ppms.engine.errors import PPMSScanCancelled
        with self.assertRaises(PPMSScanCancelled):
            self.run_worker(obj, motor, settings)
        self.assertNotIn('plane', [e[0] for e in events], "no field sweep after the Stop")
        # As any Stop of a field-commanding scan: the field to 0 Oe, then the 6221 off.
        self.assertEqual(events[-2:], [('zero',), ('off',)])

    def test_stop_prevents_next_plane_and_cleans(self):
        obj, motor, settings, events = self.harness()
        obj.runner.field_scan_worker = lambda *args, **kwargs: obj.state.scan_stop_event.set()
        self.run_worker(obj, motor, settings)
        # An angle/temperature scan keeps the magnet's setpoint and mode
        # ("I off" or Stop; user, 2026-10-09), and the source goes off.
        self.assertNotIn(('zero',), events)
        self.assertEqual(events[-1], ('off',))

    def test_a_stopped_field_scan_still_zeroes_the_field(self):
        obj, motor, settings, events = self.harness()
        settings.update(nested=dict(angle=(26.,), temperature=(300.,)), scan_mode="Field")
        obj.runner.field_scan_worker = lambda *args, **kwargs: obj.state.scan_stop_event.set()
        self.run_worker(obj, motor, settings)
        self.assertIn(('zero',), events)
        self.assertEqual(events[-1], ('off',))

    def test_stop_zeroing_and_boundary_retry_use_shared_constants(self):
        import unittest.mock as mock
        import transport.ppms.engine.runner as runner_mod

        obj, _motor, _settings, _events = self.harness()
        obj.state.scan_stop_event.set()
        recorded_field = []
        obj.state.ppms_environment_controller.set_field = (
            lambda target, rate, approach, mode: recorded_field.append((target, rate, approach, mode))
        )
        with mock.patch.object(runner_mod, "PPMS_FIELD_STOP_ZERO_RATE_OE_S", 77.0), \
             mock.patch.object(runner_mod, "PPMS_FIELD_PERSIST_ZERO_RATE_OE_S", 88.0):
            self.assertTrue(
                runner_mod.PPMSScanRunner._zero_field_after_interrupted_scan(
                    obj.runner, 50.0, 0
                )
            )
        self.assertEqual(recorded_field, [(0.0, 77.0, 0, 0)])

        # Boundary retry uses PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN instead of hardcoded 1 K/min
        obj2, motor2, settings2, _events2 = self.harness()
        settings2.update(
            scan_mode="Temperature",
            temperature_rate=20.0,
            nested=dict(angle=(26.,), temperature=(20.,)),
        )
        original = obj2.state.ppms_environment_controller.set_temperature
        temp_calls = []
        def set_temperature(target, rate, approach):
            temp_calls.append((target, rate))
            if len(temp_calls) == 1:
                raise ValueError("PPMS temperature ramp rate must not exceed 2 K/min")
            return original(target, rate, approach)
        obj2.state.ppms_environment_controller.set_temperature = set_temperature
        with mock.patch.object(runner_mod, "PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN", 2.0):
            self.run_worker(obj2, motor2, settings2)
        self.assertEqual(temp_calls, [(20., 20.), (20., 2.), (20., 20.)])

    def test_only_the_first_angle_gets_the_settling_windows(self):
        # User, 2026-10-09: the source keeps running between angles, so only
        # the first point after it was started settles.
        obj, motor, settings, events = self.harness()
        settings.update(scan_mode="Angle")
        fresh = []
        def capture_fresh(*_args, **_kwargs):
            fresh.append(obj.state.source_fresh)
            obj.state.source_fresh = False
        obj.runner.field_scan_worker = capture_fresh
        self.run_worker(obj, motor, settings)
        self.assertEqual(fresh[0], True)
        self.assertFalse(any(fresh[1:]), fresh)

    def test_the_zurich_channels_have_a_noise_floor(self):
        settled = PPMSScanRunner.first_point_settled
        # A weak 3rd harmonic (nV) wandering by 100 % between windows, on a
        # 10 mV input range: within 0.2 % of the range, so settled.
        previous = {"zurich_demod3_x_v": 2e-9, "zurich_demod3_y_v": 1e-9, "zurich_input_range_v": 0.01}
        current = {"zurich_demod3_x_v": 4e-9, "zurich_demod3_y_v": -1e-9, "zurich_input_range_v": 0.01}
        self.assertTrue(settled(previous, current))
        # Without a range (none read) it is still judged on 2 % of R.
        self.assertFalse(settled({k: v for k, v in previous.items() if "range" not in k},
                                 {k: v for k, v in current.items() if "range" not in k}))

    def test_non_field_failure_keeps_field_but_closes_source(self):
        obj, motor, settings, events = self.harness()
        def fail(*args, **kwargs): raise RuntimeError('instrument failure')
        obj.runner.field_scan_worker = fail
        with self.assertRaisesRegex(RuntimeError, 'instrument failure'):
            self.run_worker(obj, motor, settings)
        self.assertNotIn(('zero',), events)
        self.assertEqual(events[-1], ('off',))

    def test_user_stop_preserves_output_and_field(self):
        obj, motor, settings, events = self.harness()
        obj.state.scan_preserve_on_stop = True
        def stop(*args, **kwargs):
            events.clear()  # Only inspect commands after Stop was requested.
            obj.state.scan_stop_event.set()
        obj.runner.field_scan_worker = stop
        self.run_worker(obj, motor, settings)
        self.assertEqual(events, [])

    def test_failure_after_user_stop_still_cleans(self):
        obj, motor, settings, events = self.harness()
        obj.state.scan_preserve_on_stop = True
        def fail(*args, **kwargs):
            obj.state.scan_stop_event.set()
            raise RuntimeError('device fault')
        obj.runner.field_scan_worker = fail
        with self.assertRaisesRegex(RuntimeError, 'device fault'):
            self.run_worker(obj, motor, settings)
        self.assertNotIn(('zero',), events)
        self.assertEqual(events[-1], ('off',))

    def test_explicit_field_failure_still_cleans_field(self):
        obj, motor, settings, events = self.harness()
        def fail(*args, **kwargs):
            raise PPMSFieldScanError('field command failed')
        obj.runner.field_scan_worker = fail
        with self.assertRaises(PPMSFieldScanError):
            self.run_worker(obj, motor, settings)
        self.assertIn(('zero',), events)

    def test_sr830_configuration_error_preserves_field_in_both_workers(self):
        for mode in ('Angle', 'Current', 'Field', 'Angle+Temperature'):
            obj, motor, settings, events = self.harness()
            settings['scan_mode'] = mode
            obj.state.last_readback = None
            def fail(config, sink=None):
                raise RuntimeError('SR830 configuration readback mismatch')
            obj.runner.configure_transport_scan = fail
            obj.runner.field_scan_worker = types.MethodType(PPMSScanRunner.field_scan_worker, obj.runner)
            with self.assertRaisesRegex(RuntimeError, 'SR830'):
                self.run_worker(obj, motor, settings)
            self.assertNotIn(('zero',), events)

    def test_voltage_units(self):
        self.assertIn('uV', format_voltage_range(1e-6))
        self.assertIn('mV', format_voltage_range(.01))
        self.assertEqual(format_voltage_range(-.01), '--')

    def test_first_point_repeats_windows_until_two_agree(self):
        state = PPMSAppState()
        runner = PPMSScanRunner(state, post_ui=lambda callback: None)
        def sample(x):
            return dict(sr830_8_x_v=x, sr830_8_y_v=0., sr830_8_sensitivity_index=17)
        runner.average_transport_sample = lambda f, l, d, sink=None: sample(next(values))
        values = iter([1.6e-3, 2.4e-3, 2.62e-3, 2.63e-3, 2.63e-3])
        result, windows = runner._acquire_first_point(317.3, ("830_a",), 1.)
        self.assertEqual(windows, 4)                      # 2.62 -> 2.63 mV agrees within 2 %
        self.assertEqual(result["sr830_8_x_v"], 2.63e-3)  # the last window is kept
        # A channel sitting at zero settles on the full-scale floor, not on 2 % of ~0.
        values = iter([1e-9, 2e-9, 1e-9])
        result, windows = runner._acquire_first_point(317.3, ("830_a",), 1.)
        self.assertEqual(windows, 2)
        # Never settling keeps the last window after the cap.
        values = iter([i * 1e-3 for i in range(1, 20)])
        result, windows = runner._acquire_first_point(317.3, ("830_a",), 1.)
        self.assertEqual(windows, PPMS_FIRST_POINT_MAX_WINDOWS)
        self.assertEqual(result["sr830_8_x_v"], PPMS_FIRST_POINT_MAX_WINDOWS * 1e-3)


if __name__ == '__main__': unittest.main()
