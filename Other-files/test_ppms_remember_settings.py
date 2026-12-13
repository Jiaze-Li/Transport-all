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


class StartAsksWhenTheSavePlaceIsUnchanged(unittest.TestCase):
    """Start asks (No by default) when the folder and the file name are the
    ones of the last run, presets or not (user, 2026-12-13)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.settings = Path(self._tmp.name)

    def page(self):
        page = Page(self, mode="Current", main_row=("0.5", "1", "0.5"))
        page.panel.shell.settings_store = PPMSSettingsStore(self.settings)
        page.panel.ppms_save_folder_var.set(page.folder.name)
        return page

    def start(self, page, name, answer=True):
        """Start with the folder already on the card; True when the
        unchanged-place question came up."""
        page.panel.state.run_folder = None
        asked = []
        same = page.panel._ppms_same_save_place

        def spy():
            asked.append(same())
            return asked[-1]
        with mock.patch.object(page.panel, "_ppms_same_save_place", spy), \
                mock.patch.object(panel_mod.messagebox, "showwarning"):
            page.start(name, answer=answer)
        return asked == [True]

    def test_first_run_is_not_asked(self):
        page = self.page()
        self.assertFalse(self.start(page, "run1"))
        self.assertIsNotNone(page.panel.state.run_folder, "the scan started")

    def test_same_folder_and_name_asks_and_no_does_not_start(self):
        page = self.page()
        self.start(page, "run1")
        self.assertTrue(self.start(page, "run1", answer=False))
        self.assertIsNone(page.panel.state.run_folder, "No: the scan did not start")
        self.assertIn(
            "change the folder or file name first",
            page.panel.ppms_field_scan_status_var.get(),
        )

    def test_same_folder_and_name_yes_starts(self):
        page = self.page()
        self.start(page, "run1")
        self.assertTrue(self.start(page, "run1"))
        self.assertIsNotNone(page.panel.state.run_folder, "Yes: the scan started")

    def test_a_new_name_or_folder_is_not_asked(self):
        page = self.page()
        self.start(page, "run1")
        self.assertFalse(self.start(page, "run2"))
        self.assertIsNotNone(page.panel.state.run_folder)
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        page.panel.ppms_save_folder_var.set(other.name)
        self.assertFalse(self.start(page, "run2"))

    def test_the_question_says_what_is_unchanged_and_defaults_to_no(self):
        panel = self.page().panel
        panel.ppms_last_run_place = (panel.ppms_save_folder_var.get(), "run1")
        panel.ppms_file_name_var.set(" run1 ")
        with mock.patch.object(panel_mod.messagebox, "askyesno", return_value=False) as ask:
            self.assertFalse(panel._ppms_confirm_new_save_place())
        title, text = ask.call_args.args[:2]
        self.assertEqual(title, "Folder and file name not changed")
        self.assertIn("same as the last run", text)
        self.assertIn("File name: run1", text)
        self.assertTrue(text.endswith("Start anyway?"))
        self.assertEqual(ask.call_args.kwargs.get("default"), "no")
        panel.ppms_file_name_var.set("run2")
        with mock.patch.object(panel_mod.messagebox, "askyesno") as ask:
            self.assertTrue(panel._ppms_confirm_new_save_place())
        ask.assert_not_called()

    def test_the_last_run_is_remembered_across_sessions(self):
        page = self.page()
        self.start(page, "run1")
        values = json.loads(
            (self.settings / LAST_SETTINGS_FILENAME).read_text(encoding="utf-8")
        )["values"]
        self.assertEqual(values["last_run.file_name"], "run1")
        later = Page(self, mode="Current", main_row=("0.5", "1", "0.5"))
        later.panel.shell.settings_store = PPMSSettingsStore(self.settings)
        later.panel.restore_ppms_last_settings()
        later.panel.ppms_save_folder_var.set(page.folder.name)
        later.panel.ppms_file_name_var.set("run1")
        self.assertTrue(later.panel._ppms_same_save_place())
        later.panel.ppms_file_name_var.set("run2")
        self.assertFalse(later.panel._ppms_same_save_place())
