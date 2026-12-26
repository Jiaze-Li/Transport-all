"""Display-only spike handling for the Measure charts."""
import math
import unittest
from unittest.mock import Mock

from transport.ppms.ui.theme import _plot_y_bounds, _trace_y_bounds, draw_nonlocal_series


class PlotRangeTests(unittest.TestCase):
    def test_short_excursions_including_bipolar_glitches(self):
        for spike in ([165], [-130], [-120, 165], [12, 13, 12]):
            values = [-90] * 73
            values[8:8 + len(spike)] = spike
            with self.subTest(spike=spike):
                self.assertEqual(_trace_y_bounds(list(enumerate(values))), (-90, -90))

    def test_preserve_steps_endpoints_and_short_traces(self):
        for values in ([1] * 10 + [100] + [1] * 8, [100] + [1] * 72,
                       [1] * 72 + [100], [1] * 72 + [100] * 4 + [1] * 50,
                       [1] * 35 + [100] * 38):
            self.assertEqual(_trace_y_bounds(list(enumerate(values))), (1, 100))
        # The middle observation is still in range until a return is observed.
        rows = [(0., 1)] * 72 + [(0., 100)]
        self.assertEqual(_trace_y_bounds(rows), (1, 100))
        self.assertEqual(_trace_y_bounds(rows + [(0., 1)]), (1, 1))

    def test_normal_extrema_and_offset_temperatures_survive(self):
        wave = [(x, math.cos(math.radians(2*x))) for x in range(0, 361, 5)]
        self.assertEqual(_trace_y_bounds(wave), (-1., 1.))
        wave[7] = (35, 90)
        wave[22] = (110, -50)
        self.assertEqual(_plot_y_bounds({'a': wave, 'b': [(0, 8)], 'empty': []}), (-1., 8))

    def test_large_jumps_without_a_return_preserve_the_full_range(self):
        values = [0] * 35 + [1.8] + [1] * 37
        self.assertEqual(_trace_y_bounds(list(enumerate(values))), (0, 1.8))

    def test_sustained_plateaus_must_set_the_shared_range(self):
        # Even a rare plateau can be a switching signal. Only isolated
        # excursions of up to three samples are eligible for exclusion.
        for width in (4, 21, 50):
            series = {'one': list(enumerate([1.] * 600 + [90.] * width + [1.] * 600)),
                      'two': list(enumerate([-1.] * 600 + [-90.] + [-1.] * 600))}
            self.assertEqual(_plot_y_bounds(series), (-1., 90.))

    def test_large_spike_cannot_mask_a_change_of_baseline(self):
        values = [0.] * 34 + [100.] + [1.] * 38
        self.assertEqual(_trace_y_bounds(list(enumerate(values))), (0., 100.))

    def test_noisy_return_uses_local_levels_not_two_extreme_neighbours(self):
        # The edges land at opposite ends of the noise band. The local
        # baseline does recover, so none of these glitches sets the scale.
        for width in (1, 2, 3):
            noise = [-5.0, -5.1, -5.0, -4.9, -5.0] * 7
            values = noise + [-5.1] + [4.0] * width + [-4.9] + noise
            self.assertEqual(_trace_y_bounds(list(enumerate(values))), (-5.1, -4.9))
            shifted = noise + [-5.1] + [4.0] * width + [v + 2 for v in noise]
            self.assertEqual(_trace_y_bounds(list(enumerate(shifted))), (-5.1, 4.0))

    def test_short_spike_on_a_rising_trace(self):
        # Adjacent normal samples differ by 3, but the windows differ by 7.
        # Half the central span is 5. This is a ramp, not two plateaus.
        values = [0.] * 30 + [1., 2., 3., 4., 5., 25., 80., 8., 9.] + [10.] * 34
        self.assertEqual(_trace_y_bounds(list(enumerate(values))), (0., 10.))

    def test_minor_excursion_relative_to_other_curves_stays_visible(self):
        series = {'top': list(enumerate([10.] * 35 + [11.] + [10.] * 35)),
                  'bottom': [(0, 0.), (1, 0.)]}
        canvas = Mock(ppms_compact_plot=False)
        canvas.winfo_width.return_value = 600
        canvas.winfo_height.return_value = 300
        draw_nonlocal_series(canvas, series, 'x', 'y', 'wait', focus_y=True,
                             markers=True, show_legend=False)
        canvas.create_polygon.assert_not_called()
        self.assertEqual(canvas.create_oval.call_count, 73)

    def test_triangles_gaps_units_center_and_full_range(self):
        series = {'xy': [(x, -5e-6 if x < 150 else -4e-6) for x in range(0, 361, 5)]}
        series['xy'][10] = (50, .1)
        series['xy'][60] = (300, -.1)
        original = list(series['xy'])
        for focus in (True, False, True):
            canvas = Mock(ppms_compact_plot=False)
            canvas.winfo_width.return_value = 600
            canvas.winfo_height.return_value = 300
            draw_nonlocal_series(canvas, series, 'Angle', 'Y', 'wait', focus_y=focus,
                                 markers=True, auto_voltage_unit=True, show_legend=False,
                                 angle_x_range=(0, 360))
            self.assertEqual(series['xy'], original)
            labels = [c.kwargs.get('text') for c in canvas.create_text.call_args_list]
            lines = [c.args for c in canvas.create_line.call_args_list if c.kwargs.get('width') == 2]
            triangles = canvas.create_polygon.call_args_list
            if focus:
                self.assertIn('Y (µV)', labels)
                self.assertEqual([len(line) // 2 for line in lines], [10, 49, 12])
                self.assertEqual(len(triangles), 2)
                self.assertEqual([c.args[1] for c in triangles], [24, 248])
                self.assertAlmostEqual(triangles[0].args[0], 86 + 490 * 50 / 360)
                self.assertAlmostEqual(triangles[1].args[0], 86 + 490 * 300 / 360)
                self.assertAlmostEqual((lines[0][1] + lines[-1][1]) / 2, (24 + 248) / 2)
            else:
                self.assertIn('Y (mV)', labels)
                self.assertEqual(len(triangles), 0)
                self.assertEqual([len(line) // 2 for line in lines], [73])
