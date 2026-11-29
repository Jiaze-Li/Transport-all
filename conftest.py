"""Block accidental local pytest runs before collecting or importing test modules."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_GUARD_PATH = Path(__file__).resolve().parent / "Other-files" / "ci" / "remote_test_guard.py"


def _load_guard():
    spec = importlib.util.spec_from_file_location("ppms_remote_test_guard", _GUARD_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Missing remote test guard at {_GUARD_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pytest_configure(config) -> None:
    """Enforce CI-only test execution before pytest collection or imports."""
    _load_guard().enforce_remote_test_policy("pytest")
