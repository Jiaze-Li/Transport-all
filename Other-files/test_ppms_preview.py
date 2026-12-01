"""Offline tests for the isolated PPMS local UI preview seam and guards."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from transport.ppms import preview as preview_mod
from transport.ppms.state import PPMSAppState

REPO_ROOT = Path(__file__).resolve().parents[1]


class PPMSPreviewSeamTests(unittest.TestCase):
    def test_install_preview_controllers_replaces_all_hardware_owners(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            scratch = Path(tmpdir) / "scratch"
            config = preview_mod.PreviewConfig(
                scratch_dir=scratch,
                source_revision="abc1234",
                mock_connected=False,
            )
            state = PPMSAppState(lambda _msg: None)
            try:
                original_meta_path = list(sys.meta_path)
                original_guard = preview_mod._GUARD_INSTALLED
                try:
                    preview_mod.install_preview_controllers(state, config)
                    self.assertIsInstance(
                        state.ppms_environment_controller,
                        preview_mod.PreviewEnvironmentController,
                    )
                    self.assertIsInstance(
                        state.zurich_controller,
                        preview_mod.PreviewZurichController,
                    )
                    for key in ("6221", "830_a", "830_b", "830_c", "2400"):
                        self.assertIsInstance(
                            state.ppms_instrument_controllers[key],
                            preview_mod.PreviewVisaController,
                        )
                    self.assertTrue(scratch.is_dir())
                finally:
                    sys.meta_path[:] = original_meta_path
                    preview_mod._GUARD_INSTALLED = original_guard
            finally:
                state.safe_close()
                state.wait_closed(timeout=5.0)

    def test_preview_controllers_mock_cycle_and_fail_closed(self):
        logs: list[str] = []
        env = preview_mod.PreviewEnvironmentController(logs.append)
        self.assertFalse(env.connected)
        readback = env.connect("QDInstrument remote", "192.168.137.5", 11000)
        self.assertTrue(env.connected)
        self.assertIsNone(env.active)
        self.assertEqual(readback["temperature_k"], 300.0)
        updated = env.set_temperature(10.0, 5.0, 0)
        self.assertEqual(updated["temperature_k"], 10.0)
        with self.assertRaises(preview_mod.PreviewUnsupportedError):
            _ = env.nonexistent_hardware_method
        env.disconnect()
        self.assertFalse(env.connected)

        visa = preview_mod.PreviewVisaController(logs.append, "Keithley 6221", "6221")
        ident = visa.connect("GPIB0::30::INSTR")
        self.assertIn("PREVIEW-MOCK", ident)
        self.assertTrue(visa.connected)
        self.assertEqual(visa.instrument.query("OUTP:LTE?"), "0")
        with self.assertRaises(preview_mod.PreviewUnsupportedError):
            _ = visa.send_real_gpib_command
        visa.disconnect()
        self.assertFalse(visa.connected)

        zurich = preview_mod.PreviewZurichController(logs.append)
        zurich.connect_mfli("dev1234")
        self.assertTrue(zurich.mfli_connected)
        sample = zurich.read_mfli(317.3)
        self.assertEqual(sample["reference_frequency_hz"], 317.3)
        self.assertEqual(sample["X"], 0.0)
        with self.assertRaises(preview_mod.PreviewUnsupportedError):
            _ = zurich.open_real_labone_socket
        zurich.disconnect_mfli()
        self.assertFalse(zurich.mfli_connected)

    def test_hardware_import_guard_blocks_vendor_modules(self):
        original_meta_path = list(sys.meta_path)
        original_guard = preview_mod._GUARD_INSTALLED
        saved_modules = {
            name: sys.modules.pop(name)
            for name in list(sys.modules)
            if name.split(".", 1)[0] in preview_mod.BLOCKED_HARDWARE_MODULES
        }
        try:
            preview_mod._GUARD_INSTALLED = False
            preview_mod.install_preview_hardware_guard()
            for mod_name in ("pyvisa", "zhinst", "MultiPyVu", "clr", "pythonnet", "System"):
                with self.assertRaises(preview_mod.PreviewIsolationError):
                    __import__(mod_name)
        finally:
            sys.meta_path[:] = original_meta_path
            preview_mod._GUARD_INSTALLED = original_guard
            sys.modules.update(saved_modules)

    def test_write_preview_context_atomic_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "preview_state.json"
            payload = {"preview_mode": True, "scan_mode": "Field"}
            preview_mod.write_preview_context_atomic(target, payload)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), payload)
            self.assertEqual([p.name for p in Path(tmpdir).iterdir()], ["preview_state.json"])

    def test_preview_container_scripts_enforce_isolation(self):
        preview_dir = REPO_ROOT / "Other-files" / "preview"
        script_text = (preview_dir / "preview.sh").read_text(encoding="utf-8")
        entrypoint_text = (preview_dir / "entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("--network none", script_text)
        self.assertIn("127.0.0.1:", script_text)
        self.assertIn("--read-only", script_text)
        self.assertIn(":/app:ro", script_text)
        self.assertIn("--cap-drop=ALL", script_text)
        self.assertIn("ppms.preview.build_hash", script_text)
        self.assertIn("ppms.preview.source_hash", script_text)
        self.assertIn("source_fingerprint", script_text)
        self.assertNotIn("docker rm -f \"$PROXY_CONTAINER\" \"$APP_CONTAINER\" >/dev/null 2>&1 || true", script_text)
        self.assertIn("open)", script_text)
        self.assertIn("refresh)", script_text)
        self.assertIn("stop)", script_text)
        self.assertIn("use)", script_text)
        self.assertIn("--quit-idle-docker", script_text)
        self.assertIn("quit_idle_docker_desktop", script_text)
        self.assertIn("192.0.2.1", entrypoint_text)
        self.assertNotIn("192.168.137.", script_text)
        self.assertNotIn("192.168.137.", entrypoint_text)
        self.assertTrue((preview_dir / "Dockerfile").is_file())
        self.assertTrue((preview_dir / "entrypoint.sh").is_file())

    def test_mac_launcher_installer_contract(self):
        installer = REPO_ROOT / "Other-files" / "preview" / "install_mac_launcher.sh"
        self.assertTrue(installer.is_file())
        text = installer.read_text(encoding="utf-8")
        self.assertIn("Open Preview", text)
        self.assertIn("Refresh Preview", text)
        self.assertIn("Stop Preview", text)
        self.assertIn("--quit-idle-docker", text)
        self.assertIn("checkout_path", text)
        self.assertIn("NSDownloadsFolderUsageDescription", text)
        self.assertIn("osacompile", text)
        self.assertIn("codesign", text)
        self.assertIn("CFBundleIconFile", text)
        self.assertIn("Transport_PPMS_macos_icon.png", text)
        self.assertIn("Assets.car", text)
        self.assertNotIn('set_plist_string "CFBundleIconName"', text)
        import struct
        png = (Path(__file__).parent / "assets" / "Transport_PPMS_macos_icon.png").read_bytes()
        width, height, depth, color_type = struct.unpack(">IIBB", png[16:26])
        self.assertEqual((width, height, depth, color_type), (1024, 1024, 8, 6))
        self.assertNotIn("LaunchAgents", text)
        self.assertNotIn("osascript -e 'tell application \"System Events\" to make login item", text)


if __name__ == "__main__":
    unittest.main()
