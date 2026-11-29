"""Contract tests for the CI-only test-entry guard (run on GitHub Actions)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

OTHER_FILES = Path(__file__).resolve().parent
REPO_ROOT = OTHER_FILES.parent
CI_DIR = OTHER_FILES / "ci"


def _clean_env(**overrides: str) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GITHUB_ACTIONS", "CI", "TRANSPORT_ALLOW_LOCAL_TESTS"):
        env.pop(key, None)
    env.update(overrides)
    return env


class RemoteTestGuardTests(unittest.TestCase):
    def test_run_suite_blocks_default_and_no_gui_and_single_module_without_ci(self):
        cases = (
            [],
            ["--no-gui"],
            ["--module", "test_nonexistent_should_not_import"],
            ["--no-gui", "--module", "test_nonexistent_should_not_import"],
        )
        for flags in cases:
            with self.subTest(flags=flags):
                proc = subprocess.run(
                    [sys.executable, str(CI_DIR / "run_suite.py"), *flags],
                    cwd=OTHER_FILES,
                    env=_clean_env(CI="true"),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("Refusing to run", proc.stderr)
                self.assertIn("TRANSPORT_ALLOW_LOCAL_TESTS=1", proc.stderr)

    def test_run_suite_list_no_gui_works_without_ci(self):
        proc = subprocess.run(
            [sys.executable, str(CI_DIR / "run_suite.py"), "--list-no-gui"],
            cwd=OTHER_FILES,
            env=_clean_env(),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Included (", proc.stdout)
        self.assertIn("Excluded (", proc.stdout)

    def test_ppms_checks_blocks_before_tk_without_ci(self):
        proc = subprocess.run(
            [sys.executable, str(CI_DIR / "ppms_checks.py")],
            cwd=REPO_ROOT,
            env=_clean_env(CI="true"),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Refusing to run Other-files/ci/ppms_checks.py locally", proc.stderr)

    def test_conftest_hooks_block_without_ci_and_allow_with_override_or_github_actions(self):
        for conftest_path in (REPO_ROOT / "conftest.py", OTHER_FILES / "conftest.py"):
            with self.subTest(conftest=str(conftest_path)):
                code = (
                    "import importlib.util\n"
                    f"spec = importlib.util.spec_from_file_location('cf', {str(conftest_path)!r})\n"
                    "mod = importlib.util.module_from_spec(spec)\n"
                    "spec.loader.exec_module(mod)\n"
                    "mod.pytest_configure(None)\n"
                )
                blocked = subprocess.run(
                    [sys.executable, "-c", code],
                    cwd=REPO_ROOT,
                    env=_clean_env(TRANSPORT_ALLOW_LOCAL_TESTS="0"),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("Refusing to run pytest locally", blocked.stderr)

                for env_pair in ({"GITHUB_ACTIONS": "true"}, {"TRANSPORT_ALLOW_LOCAL_TESTS": "1"}):
                    allowed = subprocess.run(
                        [sys.executable, "-c", code],
                        cwd=REPO_ROOT,
                        env=_clean_env(**env_pair),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_pytest_cli_blocks_without_ci_and_allows_with_override_or_github_actions(self):
        with tempfile.TemporaryDirectory(dir=OTHER_FILES) as tmp:
            sentinel = Path(tmp) / "imported.txt"
            test_file = Path(tmp) / "test_sentinel.py"
            test_file.write_text(
                f"from pathlib import Path\n"
                f"Path({str(sentinel)!r}).write_text('imported', encoding='utf-8')\n\n"
                "def test_pass():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            for cwd in (REPO_ROOT, OTHER_FILES):
                with self.subTest(mode="blocked", cwd=str(cwd)):
                    proc = subprocess.run(
                        [sys.executable, "-m", "pytest", "-q", str(test_file)],
                        cwd=cwd,
                        env=_clean_env(CI="true"),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    output = proc.stderr + proc.stdout
                    self.assertIn("Refusing to run pytest locally", output)
                    self.assertIn("TRANSPORT_ALLOW_LOCAL_TESTS=1", output)
                    self.assertFalse(sentinel.exists())

            for env_pair in ({"GITHUB_ACTIONS": "true"}, {"TRANSPORT_ALLOW_LOCAL_TESTS": "1"}):
                with self.subTest(mode="allowed", env=env_pair):
                    sentinel.unlink(missing_ok=True)
                    proc = subprocess.run(
                        [sys.executable, "-m", "pytest", "-q", str(test_file)],
                        cwd=REPO_ROOT,
                        env=_clean_env(**env_pair),
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                    self.assertTrue(sentinel.exists())

    def test_override_allows_single_module_suite_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_path = Path(tmp) / "test_override_ok.py"
            mod_path.write_text(
                "import unittest\n"
                "class OverrideOk(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(CI_DIR / "run_suite.py"), "--no-gui", "--module", "test_override_ok"],
                cwd=tmp,
                env=_clean_env(TRANSPORT_ALLOW_LOCAL_TESTS="1"),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
