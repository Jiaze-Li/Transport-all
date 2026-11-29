"""Regression checks for upstream PPMS naming on the modular application."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from transport.ppms.app_shell import AppShell
from transport.ppms import app_shell
from transport.ppms.engine.runner import PPMSScanRunner
from transport.ppms.ui import panel as panel_mod
from transport.ppms.ui.panel import PPMSPanelView


class SavedFileNames(unittest.TestCase):
    def test_the_program_log_is_named_after_this_program(self):
        shell = AppShell.__new__(AppShell)
        shell.root = None
        with patch.object(app_shell.filedialog, "asksaveasfilename", return_value="") as ask:
            shell.save_communication_log()
        self.assertRegex(ask.call_args.kwargs["initialfile"], r"^Transport_PPMS_log_\d{8}_\d{6}\.txt$")

    def test_a_runs_csv_requires_and_uses_the_recorder(self):
        runner = PPMSScanRunner.__new__(PPMSScanRunner)
        runner.state = SimpleNamespace(run_recorder=Mock())
        row = {"field": 1}
        runner._rec_append_row(row)
        runner.state.run_recorder.append_row.assert_called_once_with(row)
        runner.state.run_recorder = None
        with self.assertRaisesRegex(RuntimeError, "No active run recorder"):
            runner._rec_append_row(row)

    def test_save_csv_as_suggests_the_runs_own_name(self):
        page = PPMSPanelView.__new__(PPMSPanelView)
        page.root = None
        page.state = SimpleNamespace(scan_rows=[dict(field=1)], run_folder=None)
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent) / "B24_field_01"
            folder.mkdir()
            page.state.run_folder = folder
            with patch.object(panel_mod.filedialog, "asksaveasfilename", return_value="") as ask:
                page.save_ppms_field_scan_csv()
            self.assertEqual(ask.call_args.kwargs["initialfile"], "B24_field_01_copy.csv")
            self.assertEqual(ask.call_args.kwargs["initialdir"], str(folder))
        page.state.run_folder = None
        with patch.object(panel_mod.filedialog, "asksaveasfilename", return_value="") as ask:
            page.save_ppms_field_scan_csv()
        self.assertRegex(ask.call_args.kwargs["initialfile"], r"^PPMS_field_scan_\d{8}_\d{6}\.csv$")
        self.assertNotIn("initialdir", ask.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
