"""Safe, explicit fast-forward sync helper for PPMS Preview Refresh."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

EXPECTED_GITHUB_REPO = "Jiaze-Li/Transport-all"
EXPECTED_BRANCH = "Transport-PPMS"
IN_PROGRESS_MARKERS = (
    "MERGE_HEAD",
    "REBASE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)

_SCP_REMOTE_RE = re.compile(r"^(?:[^@/\s]+@)?(?P<host>[^:/\s]+):(?P<path>.+)$")


@dataclasses.dataclass(frozen=True)
class SyncResult:
    """Outcome of a Preview Refresh baseline sync check/operation."""

    status: str  # "updated" | "up_to_date" | "local_only" | "blocked"
    message: str
    before_sha: str | None = None
    after_sha: str | None = None
    remote_name: str | None = None
    remote_url: str | None = None
    branch: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return dataclasses.asdict(self)


def _strip_git_suffix(path: str) -> str:
    cleaned = path.strip().rstrip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned.rstrip("/")


def matches_expected_github_repo(
    url: str,
    expected_repo: str = EXPECTED_GITHUB_REPO,
) -> bool:
    """Return True iff *url* points to *expected_repo* on github.com."""
    raw = (url or "").strip()
    if not raw:
        return False

    expected_norm = _strip_git_suffix(expected_repo.lstrip("/")).lower()
    if "/" not in expected_norm:
        return False

    if "://" in raw:
        parsed = urlparse(raw)
        if parsed.scheme.lower() not in ("https", "http", "ssh", "git"):
            return False
        host = (parsed.hostname or "").lower()
        if host != "github.com":
            return False
        repo_path = _strip_git_suffix(parsed.path.lstrip("/")).lower()
        return repo_path == expected_norm

    scp_match = _SCP_REMOTE_RE.match(raw)
    if not scp_match:
        return False
    host = scp_match.group("host").lower()
    if host != "github.com":
        return False
    repo_path = _strip_git_suffix(scp_match.group("path").lstrip("/")).lower()
    return repo_path == expected_norm


def _normalize_fixture_remote(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme.lower() == "file":
        local_path = unquote(parsed.path)
        if os.name == "nt" and len(local_path) >= 3 and local_path[0] == "/" and local_path[2] == ":":
            local_path = local_path[1:]
        return _strip_git_suffix(os.path.realpath(local_path))
    if "://" not in raw and not _SCP_REMOTE_RE.match(raw):
        return _strip_git_suffix(os.path.realpath(raw))
    return _strip_git_suffix(raw)


def matches_remote_url(
    url: str,
    *,
    expected_repo: str = EXPECTED_GITHUB_REPO,
    expected_remote_url: str | None = None,
) -> bool:
    """Verify remote URL against GitHub fork or an explicit test fixture URL."""
    if expected_remote_url:
        return _normalize_fixture_remote(url) == _normalize_fixture_remote(expected_remote_url)
    return matches_expected_github_repo(url, expected_repo)


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


def _resolve_git_path(repo_root: Path, raw_path: str) -> Path:
    p = Path(raw_path.strip())
    if not p.is_absolute():
        p = repo_root / p
    return Path(os.path.realpath(p))


def _short_sha(sha: str | None) -> str:
    if not sha:
        return "unknown"
    return sha[:7]


def _read_rebase_head_name(git_dir: Path) -> str | None:
    for folder in ("rebase-merge", "rebase-apply"):
        head_name = git_dir / folder / "head-name"
        if head_name.is_file():
            return head_name.read_text(encoding="utf-8", errors="replace").strip()
    return None


def _active_git_operations(git_dir: Path) -> list[str]:
    return [marker for marker in IN_PROGRESS_MARKERS if (git_dir / marker).exists()]


def _recheck_baseline_before_merge(
    repo_path: Path,
    git_dir: Path,
    expected_ref: str,
    before_sha: str,
) -> str | None:
    """Re-verify branch, HEAD, active ops, and cleanliness right before merge."""
    active_ops = _active_git_operations(git_dir)
    if active_ops:
        return f"Git operation started during fetch ({', '.join(active_ops)})"

    sym_proc = _run_git(repo_path, "symbolic-ref", "--quiet", "HEAD")
    current_ref = sym_proc.stdout.strip() if sym_proc.returncode == 0 else None
    if current_ref != expected_ref:
        return f"checkout switched away from {expected_ref} during fetch"

    head_proc = _run_git(repo_path, "rev-parse", "--verify", "HEAD")
    current_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else None
    if current_sha != before_sha:
        return (
            f"HEAD changed during fetch ({_short_sha(before_sha)} -> {_short_sha(current_sha)})"
        )

    status_proc = _run_git(repo_path, "status", "--porcelain=v1", "--untracked-files=normal")
    if status_proc.returncode != 0:
        return "unable to re-verify worktree cleanliness after fetch"
    if status_proc.stdout.strip():
        return "worktree became dirty during fetch"

    return None


def _select_verified_remote(
    repo_root: Path,
    *,
    expected_repo: str,
    expected_branch: str,
    expected_remote_url: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Return (remote_name, remote_url, error_message)."""
    cfg_remote = _run_git(repo_root, "config", "--get", f"branch.{expected_branch}.remote")
    tracked_remote = cfg_remote.stdout.strip() if cfg_remote.returncode == 0 else ""

    if tracked_remote:
        cfg_merge = _run_git(repo_root, "config", "--get", f"branch.{expected_branch}.merge")
        tracked_merge = cfg_merge.stdout.strip() if cfg_merge.returncode == 0 else ""
        expected_ref = f"refs/heads/{expected_branch}"
        if tracked_merge and tracked_merge != expected_ref:
            return (
                None,
                None,
                f"Baseline branch {expected_branch} tracks {tracked_merge!r} instead of {expected_ref!r}.",
            )
        url_proc = _run_git(repo_root, "remote", "get-url", tracked_remote)
        if url_proc.returncode != 0 or not url_proc.stdout.strip():
            return (
                None,
                None,
                f"Configured tracking remote {tracked_remote!r} has no readable fetch URL.",
            )
        remote_url = url_proc.stdout.strip()
        if not matches_remote_url(
            remote_url,
            expected_repo=expected_repo,
            expected_remote_url=expected_remote_url,
        ):
            return (
                None,
                None,
                f"Tracking remote {tracked_remote!r} points to {remote_url!r}, not {expected_repo}.",
            )
        return tracked_remote, remote_url, None

    remotes_proc = _run_git(repo_root, "remote")
    if remotes_proc.returncode != 0:
        return None, None, "Could not list Git remotes."

    matches: list[tuple[str, str]] = []
    for name in (ln.strip() for ln in remotes_proc.stdout.splitlines() if ln.strip()):
        url_proc = _run_git(repo_root, "remote", "get-url", name)
        if url_proc.returncode != 0:
            continue
        remote_url = url_proc.stdout.strip()
        if matches_remote_url(
            remote_url,
            expected_repo=expected_repo,
            expected_remote_url=expected_remote_url,
        ):
            matches.append((name, remote_url))

    if not matches:
        return (
            None,
            None,
            f"No configured Git remote matches {expected_repo}.",
        )
    if len(matches) > 1:
        names = ", ".join(name for name, _ in matches)
        return (
            None,
            None,
            f"Multiple Git remotes match {expected_repo} ({names}); configure branch.{expected_branch}.remote explicitly.",
        )
    return matches[0][0], matches[0][1], None


def sync_baseline_if_eligible(
    repo_root: str | Path,
    *,
    expected_repo: str = EXPECTED_GITHUB_REPO,
    expected_branch: str = EXPECTED_BRANCH,
    expected_remote_url: str | None = None,
) -> SyncResult:
    """Safely fast-forward the primary baseline checkout on explicit Refresh."""
    repo_path = Path(os.path.realpath(repo_root))

    inside = _run_git(repo_path, "rev-parse", "--is-inside-work-tree")
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return SyncResult(
            status="local_only",
            message=f"Local-only Refresh: {repo_path} is not a Git worktree; using local source only.",
        )

    top_proc = _run_git(repo_path, "rev-parse", "--show-toplevel")
    if top_proc.returncode != 0 or Path(os.path.realpath(top_proc.stdout.strip())) != repo_path:
        return SyncResult(
            status="local_only",
            message=f"Local-only Refresh: {repo_path} is not the Git worktree root; using local source only.",
        )

    head_proc = _run_git(repo_path, "rev-parse", "--verify", "HEAD")
    before_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else None

    git_dir_proc = _run_git(repo_path, "rev-parse", "--git-dir")
    common_dir_proc = _run_git(repo_path, "rev-parse", "--git-common-dir")
    if git_dir_proc.returncode != 0 or common_dir_proc.returncode != 0:
        return SyncResult(
            status="blocked",
            message="Refresh blocked: unable to inspect Git directory metadata.",
            before_sha=before_sha,
        )

    git_dir = _resolve_git_path(repo_path, git_dir_proc.stdout)
    common_dir = _resolve_git_path(repo_path, common_dir_proc.stdout)

    sym_proc = _run_git(repo_path, "symbolic-ref", "--quiet", "HEAD")
    current_ref = sym_proc.stdout.strip() if sym_proc.returncode == 0 else None
    current_branch = (
        current_ref[len("refs/heads/") :]
        if current_ref and current_ref.startswith("refs/heads/")
        else None
    )

    if git_dir != common_dir:
        desc = f"branch {current_branch}" if current_branch else "detached HEAD"
        return SyncResult(
            status="local_only",
            message=(
                f"Local-only Refresh (linked development worktree {repo_path}, "
                f"{desc} @ {_short_sha(before_sha)}); Git state left untouched."
            ),
            before_sha=before_sha,
            after_sha=before_sha,
            branch=current_branch,
        )

    expected_ref = f"refs/heads/{expected_branch}"
    if current_ref != expected_ref:
        rebase_head_name = _read_rebase_head_name(git_dir)
        if current_ref is None and rebase_head_name == expected_ref:
            return SyncResult(
                status="blocked",
                message=(
                    f"Refresh blocked: rebase is in progress on baseline branch {expected_branch}. "
                    "Finish or abort the rebase before syncing; existing preview and local changes preserved."
                ),
                before_sha=before_sha,
                branch=expected_branch,
            )
        desc = f"branch {current_branch}" if current_branch else "detached HEAD"
        return SyncResult(
            status="local_only",
            message=(
                f"Local-only Refresh ({repo_path}, {desc} @ {_short_sha(before_sha)}); "
                f"remote sync only runs on primary {expected_branch} baseline checkout."
            ),
            before_sha=before_sha,
            after_sha=before_sha,
            branch=current_branch,
        )

    active_ops = _active_git_operations(git_dir)
    if active_ops:
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: Git operation in progress ({', '.join(active_ops)}) in {repo_path}. "
                "Resolve it before syncing; local files and current preview preserved."
            ),
            before_sha=before_sha,
            branch=expected_branch,
        )

    status_proc = _run_git(repo_path, "status", "--porcelain=v1", "--untracked-files=normal")
    if status_proc.returncode != 0:
        return SyncResult(
            status="blocked",
            message="Refresh blocked: unable to check worktree cleanliness.",
            before_sha=before_sha,
            branch=expected_branch,
        )
    if status_proc.stdout.strip():
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: baseline checkout {repo_path} has uncommitted or untracked changes. "
                "Commit, stash, or move edits to a development worktree; local files and current preview preserved."
            ),
            before_sha=before_sha,
            branch=expected_branch,
        )

    if not before_sha:
        return SyncResult(
            status="blocked",
            message=f"Refresh blocked: baseline branch {expected_branch} has no valid HEAD commit.",
            branch=expected_branch,
        )

    remote_name, remote_url, remote_err = _select_verified_remote(
        repo_path,
        expected_repo=expected_repo,
        expected_branch=expected_branch,
        expected_remote_url=expected_remote_url,
    )
    if remote_err or not remote_name:
        return SyncResult(
            status="blocked",
            message=f"Refresh blocked: {remote_err} Local files and current preview preserved.",
            before_sha=before_sha,
            branch=expected_branch,
        )

    refspec = f"+refs/heads/{expected_branch}:refs/remotes/{remote_name}/{expected_branch}"
    fetch_proc = _run_git(repo_path, "fetch", "--no-tags", "--", remote_name, refspec)
    if fetch_proc.returncode != 0:
        detail = (fetch_proc.stderr or fetch_proc.stdout or "git fetch failed").strip()
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: failed to fetch {expected_branch} from {remote_name} ({remote_url}): "
                f"{detail}. Local files and current preview preserved."
            ),
            before_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    target_proc = _run_git(repo_path, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    if target_proc.returncode != 0:
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: fetched {remote_name}/{expected_branch} did not resolve to a commit. "
                "Local files and current preview preserved."
            ),
            before_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )
    target_sha = target_proc.stdout.strip()

    if before_sha == target_sha:
        return SyncResult(
            status="up_to_date",
            message=(
                f"Baseline {expected_branch} is already up to date with {remote_name}/{expected_branch} "
                f"({_short_sha(before_sha)})."
            ),
            before_sha=before_sha,
            after_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    ancestor_proc = _run_git(repo_path, "merge-base", "--is-ancestor", before_sha, target_sha)
    if ancestor_proc.returncode != 0:
        ahead_proc = _run_git(repo_path, "merge-base", "--is-ancestor", target_sha, before_sha)
        if ahead_proc.returncode == 0:
            reason = (
                f"local {expected_branch} ({_short_sha(before_sha)}) is ahead of "
                f"{remote_name}/{expected_branch} ({_short_sha(target_sha)})"
            )
        else:
            reason = (
                f"local {expected_branch} ({_short_sha(before_sha)}) has diverged from "
                f"{remote_name}/{expected_branch} ({_short_sha(target_sha)})"
            )
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: {reason}. Refusing non-fast-forward update; "
                "local commits and current preview preserved."
            ),
            before_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    recheck_err = _recheck_baseline_before_merge(repo_path, git_dir, expected_ref, before_sha)
    if recheck_err:
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: {recheck_err}. "
                "Local files and current preview preserved."
            ),
            before_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    merge_proc = _run_git(repo_path, "merge", "--ff-only", "--no-overwrite-ignore", target_sha)
    if merge_proc.returncode != 0:
        detail = (merge_proc.stderr or merge_proc.stdout or "git merge --ff-only failed").strip()
        return SyncResult(
            status="blocked",
            message=(
                f"Refresh blocked: fast-forward merge failed: {detail}. "
                "Local files and current preview preserved."
            ),
            before_sha=before_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    after_proc = _run_git(repo_path, "rev-parse", "--verify", "HEAD")
    after_sha = after_proc.stdout.strip() if after_proc.returncode == 0 else None
    if after_sha != target_sha:
        return SyncResult(
            status="blocked",
            message="Refresh blocked: post-merge HEAD did not match fetched commit.",
            before_sha=before_sha,
            after_sha=after_sha,
            remote_name=remote_name,
            remote_url=remote_url,
            branch=expected_branch,
        )

    return SyncResult(
        status="updated",
        message=(
            f"Updated baseline {expected_branch} from {_short_sha(before_sha)} to {_short_sha(after_sha)} "
            f"({remote_name}/{expected_branch})."
        ),
        before_sha=before_sha,
        after_sha=after_sha,
        remote_name=remote_name,
        remote_url=remote_url,
        branch=expected_branch,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Safe fast-forward sync for PPMS Preview Refresh.")
    parser.add_argument("--repo", default=".", help="Path to the selected Transport-PPMS checkout")
    parser.add_argument(
        "--expected-repo",
        default=EXPECTED_GITHUB_REPO,
        help="Expected GitHub owner/repo slug",
    )
    parser.add_argument(
        "--expected-branch",
        default=EXPECTED_BRANCH,
        help="Expected baseline branch name",
    )
    parser.add_argument(
        "--expected-remote-url",
        default=os.environ.get("PPMS_PREVIEW_SYNC_EXPECTED_REMOTE_URL"),
        help="Optional explicit remote URL/path override for controlled tests",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON result")
    args = parser.parse_args(argv)

    result = sync_baseline_if_eligible(
        args.repo,
        expected_repo=args.expected_repo,
        expected_branch=args.expected_branch,
        expected_remote_url=args.expected_remote_url,
    )

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False))
    elif result.status == "blocked":
        print(result.message, file=sys.stderr)
    else:
        print(result.message)

    return 1 if result.status == "blocked" else 0


if __name__ == "__main__":
    sys.exit(main())
