"""Offline tests for the isolated PPMS local UI preview seam and guards."""

from __future__ import annotations

import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from transport.ppms import preview as preview_mod
from transport.ppms.state import PPMSAppState

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_refresh_sync():
    path = REPO_ROOT / "Other-files" / "preview" / "refresh_sync.py"
    spec = importlib.util.spec_from_file_location("refresh_sync", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


refresh_sync = _load_refresh_sync()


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
        persistent_field = env.set_field(100.0, 50.0, 0, 0)
        self.assertEqual(persistent_field["field_oe"], 100.0)
        self.assertEqual(persistent_field["field_status"], "Persistent")
        driven_field = env.set_field(200.0, 50.0, 0, 1)
        self.assertEqual(driven_field["field_oe"], 200.0)
        self.assertEqual(driven_field["field_status"], "Stable Driven")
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


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def _init_repo_with_remote(root: Path) -> tuple[Path, Path]:
    bare = root / "remote.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare", "-b", "Transport-PPMS")

    local = root / "baseline"
    local.mkdir(parents=True, exist_ok=True)
    _git(local, "init", "-b", "Transport-PPMS")
    _git(local, "config", "user.name", "Test User")
    _git(local, "config", "user.email", "test@example.com")

    (local / ".gitignore").write_text("Other-files/preview/.scratch/\n", encoding="utf-8")
    (local / "Transport_PPMS.py").write_text("MAX_TEMP_RAMP_K_PER_MIN = 10.0\n", encoding="utf-8")
    _git(local, "add", ".gitignore", "Transport_PPMS.py")
    _git(local, "commit", "-m", "Initial baseline commit")
    _git(local, "remote", "add", "origin", str(bare))
    _git(local, "push", "-u", "origin", "Transport-PPMS")
    return local, bare


def _push_upstream_update(
    root: Path,
    bare: Path,
    files: dict[str, str],
    message: str = "Update from fork",
) -> str:
    pusher = root / f"pusher_{len(list(root.glob('pusher_*')))}"
    subprocess.run(
        ["git", "clone", "-b", "Transport-PPMS", str(bare), str(pusher)],
        capture_output=True,
        text=True,
        check=True,
    )
    _git(pusher, "config", "user.name", "Upstream Author")
    _git(pusher, "config", "user.email", "upstream@example.com")
    for rel, content in files.items():
        target = pusher / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _git(pusher, "add", rel)
    _git(pusher, "commit", "-m", message)
    _git(pusher, "push", "origin", "Transport-PPMS")
    return _git(pusher, "rev-parse", "HEAD")


class PPMSPreviewRefreshSyncTests(unittest.TestCase):
    def test_matches_expected_github_repo_variants(self):
        for good in (
            "https://github.com/Jiaze-Li/Transport-all.git",
            "https://github.com/Jiaze-Li/Transport-all",
            "https://github.com/jiaze-li/transport-all/",
            "https://user@github.com/Jiaze-Li/Transport-all.git",
            "git@github.com:Jiaze-Li/Transport-all.git",
            "git@github.com:Jiaze-Li/Transport-all",
            "ssh://git@github.com/Jiaze-Li/Transport-all.git",
            "ssh://git@github.com:22/Jiaze-Li/Transport-all.git",
        ):
            self.assertTrue(refresh_sync.matches_expected_github_repo(good), good)

        for bad in (
            "",
            "https://github.com/nbb2026/Transport-all.git",
            "git@github.com:nbb2026/Transport-all.git",
            "https://evil.example.com/Jiaze-Li/Transport-all.git",
            "https://github.com/Jiaze-Li/Transport-all/extra",
            "/tmp/local-repo",
            "file:///tmp/Transport-all",
        ):
            self.assertFalse(refresh_sync.matches_expected_github_repo(bad), bad)

    def test_clean_baseline_behind_fast_forwards_and_reports_up_to_date(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            new_sha = _push_upstream_update(
                root,
                bare,
                {"Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n"},
                "Raise max ramp rate to 20 K/min",
            )

            res = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res.status, "updated")
            self.assertEqual(res.after_sha, new_sha)
            self.assertEqual(_git(local, "rev-parse", "HEAD"), new_sha)
            self.assertIn("20.0", (local / "Transport_PPMS.py").read_text(encoding="utf-8"))

            res2 = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res2.status, "up_to_date")
            self.assertEqual(res2.after_sha, new_sha)

    def test_non_origin_fork_remote_selected_without_assuming_origin(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            other = root / "nbb_upstream.git"
            other.mkdir()
            _git(other, "init", "--bare", "-b", "Transport-PPMS")

            _git(local, "remote", "rename", "origin", "fork")
            _git(local, "remote", "add", "origin", str(other))
            _git(local, "branch", "--set-upstream-to=fork/Transport-PPMS", "Transport-PPMS")

            new_sha = _push_upstream_update(
                root,
                bare,
                {"Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n"},
            )
            res = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res.status, "updated")
            self.assertEqual(res.remote_name, "fork")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), new_sha)

    def test_dirty_baseline_blocked_but_ignored_scratch_allowed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            old_sha = _git(local, "rev-parse", "HEAD")
            new_sha = _push_upstream_update(
                root,
                bare,
                {"Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n"},
            )

            # Tracked modification blocks sync and preserves edit
            (local / "Transport_PPMS.py").write_text("MAX_TEMP_RAMP_K_PER_MIN = 99.0\n", encoding="utf-8")
            res_tracked = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_tracked.status, "blocked")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), old_sha)
            self.assertIn("99.0", (local / "Transport_PPMS.py").read_text(encoding="utf-8"))
            _git(local, "checkout", "--", "Transport_PPMS.py")

            # Untracked non-ignored file blocks sync and is preserved
            untracked = local / "notes.txt"
            untracked.write_text("keep me\n", encoding="utf-8")
            res_untracked = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_untracked.status, "blocked")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), old_sha)
            self.assertEqual(untracked.read_text(encoding="utf-8"), "keep me\n")
            untracked.unlink()

            # Ignored scratch file does NOT block sync
            scratch = local / "Other-files" / "preview" / ".scratch" / "preview_state.json"
            scratch.parent.mkdir(parents=True, exist_ok=True)
            scratch.write_text("{}", encoding="utf-8")
            res_clean = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_clean.status, "updated")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), new_sha)

    def test_ahead_and_diverged_baseline_blocked_without_push_or_merge(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            remote_before = _git(bare, "rev-parse", "Transport-PPMS")

            # Ahead
            (local / "local_only.txt").write_text("ahead\n", encoding="utf-8")
            _git(local, "add", "local_only.txt")
            _git(local, "commit", "-m", "Local ahead commit")
            ahead_sha = _git(local, "rev-parse", "HEAD")

            res_ahead = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_ahead.status, "blocked")
            self.assertIn("ahead", res_ahead.message)
            self.assertEqual(_git(local, "rev-parse", "HEAD"), ahead_sha)
            self.assertEqual(_git(bare, "rev-parse", "Transport-PPMS"), remote_before)

            # Diverged
            _push_upstream_update(root, bare, {"remote_only.txt": "diverged\n"})
            res_div = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_div.status, "blocked")
            self.assertIn("diverged", res_div.message)
            self.assertEqual(_git(local, "rev-parse", "HEAD"), ahead_sha)

    def test_wrong_unverified_and_ambiguous_remotes_blocked(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            other = root / "wrong.git"
            other.mkdir()
            _git(other, "init", "--bare", "-b", "Transport-PPMS")

            # Wrong remote URL on tracking remote
            _git(local, "remote", "set-url", "origin", str(other))
            res_wrong = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_wrong.status, "blocked")

            # Unset tracking and no matching remote
            _git(local, "branch", "--unset-upstream", "Transport-PPMS")
            res_none = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_none.status, "blocked")

            # Multiple ambiguous matching remotes
            _git(local, "remote", "set-url", "origin", str(bare))
            _git(local, "remote", "add", "fork2", str(bare))
            res_multi = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_multi.status, "blocked")
            self.assertIn("Multiple", res_multi.message)

    def test_fetch_failure_and_in_progress_git_ops_blocked(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)

            # Fetch failure
            missing = root / "missing.git"
            _git(local, "remote", "set-url", "origin", str(missing))
            res_fetch = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(missing))
            self.assertEqual(res_fetch.status, "blocked")
            self.assertIn("failed to fetch", res_fetch.message)

            # Restore remote and test in-progress markers
            _git(local, "remote", "set-url", "origin", str(bare))
            git_dir = Path(_git(local, "rev-parse", "--git-dir"))
            if not git_dir.is_absolute():
                git_dir = local / git_dir

            for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD"):
                marker_path = git_dir / marker
                marker_path.write_text("0" * 40 + "\n", encoding="utf-8")
                res_op = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
                self.assertEqual(res_op.status, "blocked")
                self.assertIn(marker, res_op.message)
                marker_path.unlink()

            # Detached HEAD during in-progress rebase on Transport-PPMS
            head_sha = _git(local, "rev-parse", "HEAD")
            _git(local, "checkout", "--detach", head_sha)
            rebase_dir = git_dir / "rebase-merge"
            rebase_dir.mkdir()
            (rebase_dir / "head-name").write_text("refs/heads/Transport-PPMS\n", encoding="utf-8")
            res_rebase = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_rebase.status, "blocked")
            self.assertIn("rebase", res_rebase.message.lower())

    def test_linked_worktree_and_detached_head_refresh_local_only(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            base_sha = _git(local, "rev-parse", "HEAD")
            _push_upstream_update(
                root,
                bare,
                {"Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n"},
            )

            wt = root / "dev-wt"
            _git(local, "worktree", "add", "-b", "feat/dev-task", str(wt), "Transport-PPMS")
            res_wt = refresh_sync.sync_baseline_if_eligible(wt, expected_remote_url=str(bare))
            self.assertEqual(res_wt.status, "local_only")
            self.assertEqual(_git(wt, "rev-parse", "HEAD"), base_sha)
            self.assertEqual(_git(local, "rev-parse", "HEAD"), base_sha)

            _git(local, "checkout", "--detach", base_sha)
            res_det = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res_det.status, "local_only")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), base_sha)

    def test_no_overwrite_ignore_preserves_ignored_local_file(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)

            # Configure ignored pattern in both local and remote, then force-add colliding file upstream.
            (local / ".gitignore").write_text("Other-files/preview/.scratch/\n*.log\n", encoding="utf-8")
            _git(local, "add", ".gitignore")
            _git(local, "commit", "-m", "Ignore *.log")
            _git(local, "push", "origin", "Transport-PPMS")
            base_sha = _git(local, "rev-parse", "HEAD")

            local_log = local / "local.log"
            local_log.write_text("precious local log\n", encoding="utf-8")

            pusher = root / "pusher_ignore"
            subprocess.run(
                ["git", "clone", "-b", "Transport-PPMS", str(bare), str(pusher)],
                capture_output=True,
                text=True,
                check=True,
            )
            _git(pusher, "config", "user.name", "Upstream Author")
            _git(pusher, "config", "user.email", "upstream@example.com")
            (pusher / "local.log").write_text("upstream overwritten log\n", encoding="utf-8")
            _git(pusher, "add", "-f", "local.log")
            _git(pusher, "commit", "-m", "Force-add colliding ignored file")
            _git(pusher, "push", "origin", "Transport-PPMS")

            res = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
            self.assertEqual(res.status, "blocked")
            self.assertEqual(_git(local, "rev-parse", "HEAD"), base_sha)
            self.assertEqual(local_log.read_text(encoding="utf-8"), "precious local log\n")

    def test_post_fetch_recheck_blocks_concurrent_worktree_or_branch_change(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            local, bare = _init_repo_with_remote(root)
            base_sha = _git(local, "rev-parse", "HEAD")
            _push_upstream_update(
                root,
                bare,
                {"Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n"},
            )

            original_run_git = refresh_sync._run_git

            def run_with_post_fetch_hook(hook):
                merge_called = False

                def wrapped(repo_root: Path, *args: str):
                    nonlocal merge_called
                    if args and args[0] == "merge":
                        merge_called = True
                    proc = original_run_git(repo_root, *args)
                    if args and args[0] == "fetch" and proc.returncode == 0:
                        hook()
                    return proc

                refresh_sync._run_git = wrapped
                try:
                    res = refresh_sync.sync_baseline_if_eligible(local, expected_remote_url=str(bare))
                finally:
                    refresh_sync._run_git = original_run_git
                self.assertFalse(merge_called)
                return res

            # (a) Tracked file modified during fetch
            res_dirty = run_with_post_fetch_hook(
                lambda: (local / "Transport_PPMS.py").write_text("MAX_TEMP_RAMP_K_PER_MIN = 77.0\n", encoding="utf-8")
            )
            self.assertEqual(res_dirty.status, "blocked")
            self.assertIn("dirty during fetch", res_dirty.message)
            self.assertIn("77.0", (local / "Transport_PPMS.py").read_text(encoding="utf-8"))
            _git(local, "checkout", "--", "Transport_PPMS.py")

            # (b) Branch switched during fetch
            res_branch = run_with_post_fetch_hook(
                lambda: _git(local, "checkout", "-b", "other-branch")
            )
            self.assertEqual(res_branch.status, "blocked")
            self.assertIn("switched away", res_branch.message)
            self.assertEqual(_git(local, "symbolic-ref", "--short", "HEAD"), "other-branch")
            _git(local, "checkout", "Transport-PPMS")

            # (c) HEAD moved during fetch
            def move_head():
                (local / "concurrent.txt").write_text("concurrent\n", encoding="utf-8")
                _git(local, "add", "concurrent.txt")
                _git(local, "commit", "-m", "Concurrent commit during fetch")

            res_head = run_with_post_fetch_hook(move_head)
            self.assertEqual(res_head.status, "blocked")
            self.assertIn("HEAD changed during fetch", res_head.message)
            self.assertNotEqual(_git(local, "rev-parse", "HEAD"), base_sha)


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):  # noqa: A002
        return


@unittest.skipIf(sys.platform == "win32", "preview.sh is a POSIX bash script; verified on Linux CI")
class PPMSPreviewRefreshEntrypointTests(unittest.TestCase):
    def _create_stub_bin(self, bin_dir: Path, log_dir: Path) -> None:
        bin_dir.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)

        docker_stub = bin_dir / "docker"
        docker_stub.write_text(
            f"""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "{log_dir}/docker.log"
cmd="${{1:-}}"
case "$cmd" in
  info) exit 0 ;;
  ps) exit 0 ;;
  volume) exit 0 ;;
  build)
    while [[ $# -gt 0 ]]; do
      if [[ "$1" == "--label" ]]; then
        val="${{2#ppms.preview.build_hash=}}"
        printf '%s' "$val" > "{log_dir}/image_build_hash"
        shift 2
      else
        shift
      fi
    done
    exit 0
    ;;
  image)
    cat "{log_dir}/image_build_hash" 2>/dev/null || true
    exit 0
    ;;
  inspect)
    echo "false"
    exit 0
    ;;
  rm) exit 0 ;;
  run) exit 0 ;;
  *) exit 0 ;;
esac
""",
            encoding="utf-8",
        )
        docker_stub.chmod(0o755)

        for opener in ("open", "xdg-open"):
            op = bin_dir / opener
            op.write_text(
                f"""#!/usr/bin/env bash
echo "{opener} $*" >> "{log_dir}/open.log"
exit 0
""",
                encoding="utf-8",
            )
            op.chmod(0o755)

    def _seed_preview_files(self, repo: Path) -> None:
        preview_src = REPO_ROOT / "Other-files" / "preview"
        preview_dst = repo / "Other-files" / "preview"
        preview_dst.mkdir(parents=True, exist_ok=True)
        for name in ("preview.sh", "refresh_sync.py", "Dockerfile", "entrypoint.sh"):
            shutil.copy2(preview_src / name, preview_dst / name)
        (preview_dst / "preview.sh").chmod(0o755)
        (repo / ".gitignore").write_text("Other-files/preview/.scratch/\n", encoding="utf-8")
        (repo / "Transport_PPMS.py").write_text("MAX_TEMP_RAMP_K_PER_MIN = 10.0\n", encoding="utf-8")

    def test_refresh_entrypoint_syncs_reexecs_once_and_preserves_other_commands(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            root = Path(tmpdir)
            bare = root / "remote.git"
            bare.mkdir()
            _git(bare, "init", "--bare", "-b", "Transport-PPMS")

            local = root / "baseline"
            local.mkdir()
            _git(local, "init", "-b", "Transport-PPMS")
            _git(local, "config", "user.name", "Test User")
            _git(local, "config", "user.email", "test@example.com")
            self._seed_preview_files(local)
            _git(local, "add", ".")
            _git(local, "commit", "-m", "Initial preview repo")
            _git(local, "remote", "add", "origin", str(bare))
            _git(local, "push", "-u", "origin", "Transport-PPMS")
            initial_sha = _git(local, "rev-parse", "HEAD")

            # Push remote update touching source, Dockerfile, and preview.sh
            updated_preview = (local / "Other-files" / "preview" / "preview.sh").read_text(encoding="utf-8")
            updated_preview = updated_preview.replace(
                'echo "PPMS preview started (rev $rev)."',
                'echo "UPDATED_PREVIEW_SCRIPT_MARKER"\n    echo "PPMS preview started (rev $rev)."',
            )
            updated_dockerfile = (local / "Other-files" / "preview" / "Dockerfile").read_text(encoding="utf-8") + "\n# updated\n"
            new_sha = _push_upstream_update(
                root,
                bare,
                {
                    "Transport_PPMS.py": "MAX_TEMP_RAMP_K_PER_MIN = 20.0\n",
                    "Other-files/preview/preview.sh": updated_preview,
                    "Other-files/preview/Dockerfile": updated_dockerfile,
                },
                "Update source, Dockerfile, and preview.sh",
            )

            stub_bin = root / "bin"
            log_dir = root / "logs"
            self._create_stub_bin(stub_bin, log_dir)

            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                env = os.environ.copy()
                env["PATH"] = f"{stub_bin}:{env.get('PATH', '')}"
                env["PPMS_PREVIEW_PORT"] = str(port)
                env["PPMS_PREVIEW_SYNC_EXPECTED_REMOTE_URL"] = str(bare)
                env.pop("PPMS_PREVIEW_REFRESH_SYNCED", None)

                # 1. open/start/stop/rebuild must NOT sync when behind
                open_proc = subprocess.run(
                    ["bash", str(local / "Other-files" / "preview" / "preview.sh"), "open"],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(open_proc.returncode, 0, open_proc.stderr)
                self.assertEqual(_git(local, "rev-parse", "HEAD"), initial_sha)

                # Clear logs before testing refresh
                (log_dir / "docker.log").unlink(missing_ok=True)
                (log_dir / "open.log").unlink(missing_ok=True)

                # 2. refresh fast-forwards, re-execs updated preview.sh once, builds once, launches once
                ref_proc = subprocess.run(
                    ["bash", str(local / "Other-files" / "preview" / "preview.sh"), "refresh"],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(ref_proc.returncode, 0, ref_proc.stderr)
                self.assertEqual(_git(local, "rev-parse", "HEAD"), new_sha)
                self.assertIn("UPDATED_PREVIEW_SCRIPT_MARKER", ref_proc.stdout)
                self.assertIn(f"PPMS preview started (rev {new_sha[:7]}).", ref_proc.stdout)
                open_lines = (log_dir / "open.log").read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(open_lines), 1)
                docker_log = (log_dir / "docker.log").read_text(encoding="utf-8")
                self.assertIn("--network none", docker_log)
                self.assertEqual(sum(1 for ln in docker_log.splitlines() if ln.startswith("build ")), 1)

                # 3. Dirty baseline fails closed without touching docker rm / docker run
                (log_dir / "docker.log").unlink(missing_ok=True)
                (local / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
                blocked_proc = subprocess.run(
                    ["bash", str(local / "Other-files" / "preview" / "preview.sh"), "refresh"],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertNotEqual(blocked_proc.returncode, 0)
                self.assertIn("uncommitted or untracked", blocked_proc.stderr)
                self.assertFalse((log_dir / "docker.log").exists())
                (local / "dirty.txt").unlink()

                # 4. Linked worktree refresh stays local-only
                wt = root / "pr-wt"
                _git(local, "worktree", "add", "-b", "feat/pr-check", str(wt), initial_sha)
                wt_proc = subprocess.run(
                    ["bash", str(wt / "Other-files" / "preview" / "preview.sh"), "refresh"],
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False,
                )
                self.assertEqual(wt_proc.returncode, 0, wt_proc.stderr)
                self.assertEqual(_git(wt, "rev-parse", "HEAD"), initial_sha)
                self.assertIn("Local-only Refresh", wt_proc.stdout)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
