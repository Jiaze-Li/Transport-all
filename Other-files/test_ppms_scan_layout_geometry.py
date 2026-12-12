"""Real Tk geometry regression: PPMS scan/Live readings panels must not overlap."""

from __future__ import annotations

import tempfile
import tkinter as tk
import unittest
from itertools import combinations
from pathlib import Path

from transport.ppms import preview as preview_mod
from transport.ppms.app_shell import AppShell

MODES = ("Field", "Temperature", "Field+Temperature", "Current+Temperature",
         "Frequency+Current", "Angle+Field")
SIZES = ((1700, 1000), (1300, 950), (1000, 900), (800, 900))


def _rect(widget):
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    return x, y, x + widget.winfo_width(), y + widget.winfo_height()


def _overlap(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 1 and min(a[3], b[3]) - max(a[1], b[1]) > 1


class PPMSScanLayoutGeometryTests(unittest.TestCase):
    def assert_siblings_disjoint(self, parent, label):
        kids = [w for w in parent.grid_slaves() if w.winfo_ismapped()]
        for a, b in combinations(kids, 2):
            self.assertFalse(
                _overlap(_rect(a), _rect(b)),
                f"{label}: {a} {_rect(a)} overlaps {b} {_rect(b)}",
            )
        return kids

    def test_scan_and_live_readings_do_not_overlap(self):
        """The 2026-12-12 layout: readings on top, the Scan card, Manual and
        the Instruments bar down the left, the plots on the right; nothing
        overlaps or is clipped at any window size or scan mode."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config = preview_mod.PreviewConfig(
                scratch_dir=Path(tmpdir) / "scratch",
                source_revision="geometry",
                mock_connected=False,
            )
            root = tk.Tk()
            app = AppShell(root, preview_config=config)
            try:
                panel = app.ppms_panel
                scan = panel.ppms_scan_card
                actions = panel.ppms_field_scan_start_button.master
                self.assertIs(actions.master, scan)
                outer = panel.ppms_metrics_frame.master
                left = panel.ppms_left_column
                for connected in (False, True):
                    preview_mod.apply_preview_mock_connection(app, connected)
                    for width, height in SIZES:
                        root.geometry(f"{width}x{height}")
                        for mode in MODES:
                            panel.ppms_simple_mode.set(mode)
                            panel.ppms_scan_mode_combo.event_generate("<<ComboboxSelected>>")
                            for _ in range(3):
                                root.update()
                            tag = f"{mode} {width}x{height} connected={connected}"
                            self.assertTrue(scan.winfo_ismapped(), tag)
                            self.assertTrue(panel.ppms_metrics_frame.winfo_ismapped(), tag)
                            self.assertTrue(panel.ppms_manual_card.winfo_ismapped(), tag)
                            self.assertTrue(panel.ppms_plot_frame.winfo_ismapped(), tag)
                            self.assert_siblings_disjoint(outer, f"outer {tag}")
                            self.assert_siblings_disjoint(left, f"left {tag}")
                            self.assert_siblings_disjoint(scan, f"scan {tag}")
                            self.assert_siblings_disjoint(actions, f"actions {tag}")
                            # One red button at a time: Start when idle.
                            self.assertTrue(panel.ppms_field_scan_start_button.winfo_ismapped(), tag)
                            self.assertFalse(panel.ppms_field_scan_stop_button.winfo_ismapped(), tag)
                            for button in (
                                panel.ppms_field_scan_start_button,
                                panel.ppms_zero_persist_button,
                            ):
                                self.assertTrue(button.winfo_ismapped(), tag)
                                self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth() - 1, tag)
                                self.assertTrue(
                                    _rect(scan)[2] >= _rect(button)[2] and _rect(scan)[3] >= _rect(button)[3],
                                    f"button clipped by scan frame: {tag}",
                                )
                            if mode != MODES[0]:
                                continue
                            # Connections is a page of its own (2026-12-12),
                            # the first tab; all of its card is on the page.
                            panel.show_ppms_connections(True)
                            for _ in range(3):
                                root.update()
                            page = panel.ppms_connections_window
                            box = panel.ppms_connections_frame
                            self.assertEqual(str(app.notebook.select()), str(page), tag)
                            self.assertEqual(app.notebook.index(page), 0, tag)
                            self.assertTrue(box.winfo_ismapped(), tag)
                            self.assertGreaterEqual(box.winfo_width(), box.winfo_reqwidth() - 1, tag)
                            # Instruments and Safe to control are on this
                            # page too, under the table or beside it.
                            for part in (panel.ppms_instruments_bar, panel.ppms_safety_card):
                                self.assertTrue(part.winfo_ismapped(), tag)
                            shown = (panel.ppms_safety_check if connected
                                     else panel.ppms_safety_wait_label)
                            self.assertTrue(shown.winfo_ismapped(), tag)
                            self.assertTrue(panel.ppms_connections_open, tag)
                            panel.show_ppms_connections(False)
                            for _ in range(3):
                                root.update()
                            self.assertEqual(str(app.notebook.select()), str(app.ppms_panel_tab), tag)
                            self.assertFalse(panel.ppms_connections_open, tag)
            finally:
                try:
                    root.destroy()
                except tk.TclError:
                    pass


if __name__ == "__main__":
    unittest.main()
