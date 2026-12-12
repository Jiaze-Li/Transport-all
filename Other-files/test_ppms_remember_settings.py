"""The PPMS page saves its last settings when a scan starts (in case the
program does not close normally), says so when that fails without stopping
the scan, and fills in only values its boxes can hold (user, 2026-12-12).

No Tk window and no instrument: the real page on stand-in widgets with the
fake rack of test_ppms_run_save_zero; the settings go to a temporary folder.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import transport.ppms.ui.panel as panel_mod
from transport.ppms.settings import LAST_SETTINGS_FILENAME, PPMSSettingsStore, SettingsError
from test_ppms_run_save_zero import Page
from test_ppms_sr830_tc import build_ppms_panel


class StartSavesLastSettings(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)

    def page(self):
        page = Page(self, mode="Current", main_row=("0.5", "1", "0.5"))
        page.panel.shell.settings_store = PPMSSettingsStore(self.folder)
        return page

    def test_start_writes_the_boxes_of_the_scan(self):
        page = self.page()
        with mock.patch.object(panel_mod.messagebox, "showwarning") as warning:
            page.start("sampleB")
        self.assertIsNotNone(page.panel.state.run_folder, "the scan started")
        warning.assert_not_called()
        values = json.loads((self.folder / LAST_SETTINGS_FILENAME).read_text(encoding="utf-8"))["values"]
        self.assertEqual(values["scan.mode"], "Current")
        self.assertEqual(
            [values[f"scan.sweep.{part}"] for part in ("start", "end", "step")], ["0.5", "1", "0.5"]
        )
        self.assertEqual(values["save.file_name"], "sampleB")
        self.assertEqual(values["manual.angle.target_deg"], "26")
        self.assertFalse(values["lockin.zurich.measure"])
        self.assertNotIn("preset.selected", values)

    def test_a_failed_save_is_said_once_and_the_scan_goes_on(self):
        page = self.page()
        store = page.panel.shell.settings_store
        with mock.patch.object(
            store, "save_last", side_effect=SettingsError("Could not write X: disk full")
        ), mock.patch.object(panel_mod.messagebox, "showwarning") as warning:
            page.start("run1")
            self.assertIsNotNone(page.panel.state.run_folder, "the scan started anyway")
            warning.assert_called_once()
            title, text = warning.call_args.args[:2]
            self.assertEqual(title, "PPMS settings not saved")
            self.assertIn("disk full", text)
            page.panel.state.run_folder = None
            page.start("run2")
            self.assertEqual(warning.call_count, 1, "the same problem is shown once")
        self.assertFalse((self.folder / LAST_SETTINGS_FILENAME).exists())


class FillOnlyWhatFits(unittest.TestCase):
    def test_values_of_the_wrong_kind_are_skipped(self):
        panel, _ttk = build_ppms_panel()
        port_before = panel.ppms_port_var.get()
        mode_before = panel.ppms_simple_mode.get()
        filled = panel._ppms_fill_values(
            panel._ppms_last_fields(),
            {
                "connections.ppms_host": "192.168.1.7",
                "connections.ppms_port": "not a port",
                "scan.mode": "No such mode",
                "lockin.zurich.measure": "yes",
                "lockin.sr830_tc": "7 s",
                "zurich.harmonic": "4",
                "scan.settle_s": "12",
                "unknown.key": "x",
            },
        )
        self.assertEqual(sorted(filled), ["connections.ppms_host", "scan.settle_s"])
        self.assertEqual(panel.ppms_host_var.get(), "192.168.1.7")
        self.assertEqual(panel.ppms_port_var.get(), port_before)
        self.assertEqual(panel.ppms_simple_mode.get(), mode_before)
        self.assertTrue(panel.ppms_lockin_selection["zurich"].get())
        self.assertEqual(panel.ppms_field_scan_stable_var.get(), "12")

    def test_port_range(self):
        accepts = panel_mod.PPMSPanelView._ppms_accepts
        self.assertTrue(accepts(5000, "port", ()))
        for bad in (0, 70000, True, "5000", 50.0):
            with self.subTest(bad=bad):
                self.assertFalse(accepts(bad, "port", ()))

    def test_no_store_saves_nothing(self):
        panel, _ttk = build_ppms_panel()
        self.assertIsNone(panel.save_ppms_last_settings())


if __name__ == "__main__":
    unittest.main()
