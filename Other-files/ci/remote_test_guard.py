"""Fail-fast guard enforcing GitHub Actions execution for PPMS test entrypoints."""

from __future__ import annotations

import os
import sys
from typing import Mapping

GITHUB_ACTIONS_ENV = "GITHUB_ACTIONS"
LOCAL_OVERRIDE_ENV = "TRANSPORT_ALLOW_LOCAL_TESTS"


def is_remote_test_execution_allowed(env: Mapping[str, str] | None = None) -> bool:
    """Return True only on GitHub Actions or with explicit local authorization."""
    source = os.environ if env is None else env
    return (
        source.get(GITHUB_ACTIONS_ENV) == "true"
        or source.get(LOCAL_OVERRIDE_ENV) == "1"
    )


def format_guard_message(entrypoint: str) -> str:
    """Return an actionable refusal message for blocked local test runs."""
    return (
        f"Refusing to run {entrypoint} locally: PPMS formal tests and GUI/layout "
        "checks must run on GitHub Actions (.github/workflows/ppms-tests.yml).\n"
        "Push to your PR branch to run tests on GitHub-hosted runners.\n"
        f"If the user explicitly authorized this local run, set {LOCAL_OVERRIDE_ENV}=1."
    )


def enforce_remote_test_policy(entrypoint: str) -> None:
    """Exit nonzero before test imports/discovery/GUI if local execution is not allowed."""
    if is_remote_test_execution_allowed():
        return
    print(format_guard_message(entrypoint), file=sys.stderr)
    raise SystemExit(2)
