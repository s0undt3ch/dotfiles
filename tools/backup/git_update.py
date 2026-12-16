"""Fetch every git repository under a directory."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from toolr import Context, command
from toolr.types import DirectoryPath
from toolr.utils.command import CommandTimeoutError

from tools.backup._rules import JUNK_DIRS

SKIPPED_DIRS = JUNK_DIRS | {".cache", ".nox", ".tox", "venv"}


@command(group="files")
def git_update(ctx: Context, path: DirectoryPath) -> None:
    """Fetch every git repository under a directory, and fast-forward its main branch.

    Fetches from `upstream`, or `origin` without one, tags included. The main
    branch only moves when that needs no merge or rebase and overwrites no local
    file.

    Args:
        path: Where to look for repositories, at any depth.
    """
    failed = [repo for repo in _repositories(ctx, path) if not _update(ctx, repo)]
    if failed:
        ctx.exit(1, f"could not fetch: {', '.join(map(str, failed))}")


def _git(ctx: Context, repo: Path, *args: str) -> tuple[bool, str]:
    try:
        result = ctx.run(
            "git", "-c", "core.fsmonitor=false", "-C", str(repo), *args,
            capture_output=True, stream_output=False, timeout_secs=600,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except CommandTimeoutError:
        return False, "timed out"
    ok = result.returncode == 0
    return ok, (result.stdout if ok else result.stderr).read().strip()


def _repositories(ctx: Context, path: Path) -> Iterator[Path]:
    """Yield one working tree per repository, so linked worktrees are not repeated."""
    seen = set()
    unreadable = lambda error: ctx.warn(f"could not read: {error.filename}")
    for directory, subdirectories, files in os.walk(path, onerror=unreadable):
        is_repo = ".git" in subdirectories or ".git" in files
        subdirectories[:] = sorted(set(subdirectories) - SKIPPED_DIRS - {".git"})
        if not is_repo:
            continue
        repo = Path(directory)
        ok, common = _git(ctx, repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        key = common if ok else directory
        if key not in seen:
            seen.add(key)
            yield repo


def _update(ctx: Context, repo: Path) -> bool:
    """Say what happened to a repository. False when it could not be fetched."""
    ok, output = _git(ctx, repo, "remote")
    if not ok:
        ctx.error(f"{repo}: {output}")
        return False
    remote = next((name for name in ("upstream", "origin") if name in output.split()), None)
    if remote is None:
        ctx.info(f"{repo}: skipped, no upstream or origin")
        return True
    ok, output = _git(ctx, repo, "fetch", "--no-tags", remote)
    if not ok:
        ctx.error(f"{repo}: fetch failed\n{output}")
        return False
    # A tag moved on the remote fails this fetch, and must not hold the branch back.
    ok, output = _git(ctx, repo, "fetch", "--tags", remote)
    if not ok:
        ctx.warn(f"{repo}: tags not all fetched\n{output}")
    ctx.info(f"{repo}: {_fast_forward(ctx, repo, remote)}")
    return True


def _fast_forward(ctx: Context, repo: Path, remote: str) -> str:
    ok, head = _git(ctx, repo, "symbolic-ref", f"refs/remotes/{remote}/HEAD")
    candidates = [head.removeprefix(f"refs/remotes/{remote}/")] if ok else ["main", "master"]
    for branch in candidates:
        local, upstream = f"refs/heads/{branch}", f"refs/remotes/{remote}/{branch}"
        has_local, old = _git(ctx, repo, "rev-parse", "--verify", "--quiet", local)
        has_upstream, new = _git(ctx, repo, "rev-parse", "--verify", "--quiet", upstream)
        if has_local and has_upstream:
            break
    else:
        return "fetched, no main branch to update"
    if old == new:
        return f"{branch} is up to date"
    if not _git(ctx, repo, "merge-base", "--is-ancestor", local, upstream)[0]:
        return f"fetched, {branch} has commits {remote} does not"

    worktree = _checkout_of(ctx, repo, local)
    if worktree:
        ok, output = _git(ctx, worktree, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", upstream)
    else:
        ok, output = _git(ctx, repo, "fetch", ".", f"{upstream}:{local}")
    return f"fast-forwarded {branch}" if ok else f"fetched, {branch} left alone\n{output}"


def _checkout_of(ctx: Context, repo: Path, ref: str) -> Path | None:
    _, output = _git(ctx, repo, "worktree", "list", "--porcelain")
    worktree = None
    for line in output.splitlines():
        if line.startswith("worktree "):
            worktree = Path(line.removeprefix("worktree "))
        elif line == f"branch {ref}":
            return worktree
    return None
