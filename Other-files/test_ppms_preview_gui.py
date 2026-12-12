"""CI GUI integration tests for the isolated PPMS local UI preview."""

from __future__ import annotations

import json
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from transport.ppms import preview as preview_mod
from transport.ppms.app_shell import AppShell


class PPMSPreviewGuiTests(unittest.TestCase):
    def test_preview_app_startup_mock_toggle_context_and_guards(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scratch = Path(tmpdir) / "scratch"
            config = preview_mod.PreviewConfig(
                scratch_dir=scratch,
                source_revision="testrev",
                mock_connected=False,
            )
            original_meta_path = list(sys.meta_path)
            original_guard = preview_mod._GUARD_INSTALLED
            root = tk.Tk()
            root.withdraw()
            app = AppShell(root, preview_config=config)
            try:
                root.update()
                # 1. Preview mode must be recognized by PPMSPanelView
                self.assertIsNotNone(app.ppms_panel._preview_config())
                self.assertIn("PREVIEW", root.title())

                # 2. Mock Connect / Disconnect must succeed without AttributeError
                preview_mod.apply_preview_mock_connection(app, True)
                root.update()
                self.assertTrue(app.state.ppms_environment_controller.connected)
                self.assertTrue(app.state.zurich_controller.mfli_connected)
                self.assertIn("Connected", app.ppms_panel.zurich_status.get())
                self.assertIn("Connected", app.ppms_panel.ppms_connection_var.get())

                # Mock Zurich readback must match _display_zurich_sample keys
                sample = app.state.zurich_controller.read_mfli(317.3)
                app.ppms_panel._display_zurich_sample(sample)

                # 3. Switch scan mode and verify UI context snapshot
                app.ppms_panel.ppms_simple_mode.set("Temperature")
                ctx = preview_mod.collect_preview_ui_context(app)
                self.assertTrue(ctx["preview_mode"])
                self.assertTrue(ctx["mock_connected"])
                self.assertEqual(ctx["scan_mode"], "Temperature")
                self.assertEqual(ctx["current_tab"], "Measure")
                self.assertTrue(ctx["visible_selections"]["acquisition_s"])
                self.assertEqual(
                    ctx["visible_selections"]["scan_mode"], "Temperature"
                )

                # Atomic context write works
                ctx_file = config.resolved_context_file()
                preview_mod.write_preview_context_atomic(ctx_file, ctx)
                loaded = json.loads(ctx_file.read_text(encoding="utf-8"))
                self.assertEqual(loaded["scan_mode"], "Temperature")

                # 4. Motor and Helium CSV guards stay inside preview/scratch
                with mock.patch("transport.ppms.ui.panel.messagebox.showinfo") as info:
                    app.ppms_panel._ppms_motor_action("move")
                    info.assert_called_once()

                app.ppms_panel._append_ppms_helium_csv(10.0, 75.0)
                self.assertIsNotNone(app.ppms_panel.ppms_helium_csv_path)
                self.assertEqual(
                    app.ppms_panel.ppms_helium_csv_path.parent.resolve(),
                    scratch.resolve(),
                )

                # 5. Disconnect Mock works cleanly
                preview_mod.apply_preview_mock_connection(app, False)
                root.update()
                self.assertFalse(app.state.ppms_environment_controller.connected)
                self.assertFalse(app.state.zurich_controller.mfli_connected)
                self.assertEqual(app.ppms_panel.zurich_status.get(), "Not connected")
            finally:
                app.closing = True
                app.state.safe_close()
                app.state.wait_closed(timeout=5.0)
                try:
                    root.destroy()
                except tk.TclError:
                    pass
                sys.meta_path[:] = original_meta_path
                preview_mod._GUARD_INSTALLED = original_guard


if __name__ == "__main__":
    unittest.main()
