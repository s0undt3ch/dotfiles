"""Walk a tree and list what goes into the archive."""

from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tools._backup._rules import BUILD_DIRS, Verdict, classify


@dataclass
class Repo:
    """What git says about one work tree."""

    tracked: set[Path]
    tracked_dirs: set[Path]
    allowed: set[Path]
    allowed_dirs: set[Path]


@dataclass
class Selection:
    paths: list[Path] = field(default_factory=list)
    secrets: list[Path] = field(default_factory=list)
    skipped_worktrees: list[Path] = field(default_factory=list)
    unreadable: list[Path] = field(default_factory=list)
    size: int = 0
    secret_repos: dict[Path, Repo | None] = field(default_factory=dict, repr=False)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    # fsmonitor is a program named by the repository's own config.
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(cwd), *args],
        capture_output=True,
        check=False,
    )


def _ls_files(cwd: Path, *args: str) -> set[Path] | None:
    result = _git(cwd, "ls-files", "-z", *args)
    if result.returncode != 0:
        return None
    return {cwd / os.fsdecode(name) for name in result.stdout.split(b"\0") if name}


def _parents(paths: set[Path], top: Path) -> set[Path]:
    found: set[Path] = set()
    for path in paths:
        for parent in path.parents:
            if parent == top or parent in found:
                break
            found.add(parent)
    return found


def _load_repo(top: Path) -> Repo | None:
    tracked = _ls_files(top, "--cached")
    allowed = _ls_files(top, "--cached", "--others", "--exclude-standard")
    if tracked is None or allowed is None:
        return None
    return Repo(tracked, _parents(tracked, top), allowed, _parents(allowed, top))


def _enclosing_repo(root: Path) -> Repo | None:
    # A path the user names is backed up even if an outer repository ignores it.
    if _git(root, "rev-parse", "--is-inside-work-tree").stdout.strip() != b"true":
        return None
    if _git(root, "check-ignore", "-q", ".").returncode == 0:
        return None
    return _load_repo(root)


def _is_redundant_worktree(path: Path, root: Path) -> bool:
    """Whether `path` is a linked worktree of a repository inside `root`."""
    try:
        text = (path / ".git").read_text(errors="surrogateescape").strip()
    except OSError:
        return False
    if not text.startswith("gitdir:"):
        return False
    gitdir = (path / text.removeprefix("gitdir:").strip()).resolve()
    if gitdir.parent.name != "worktrees" or gitdir.parent.parent.name != ".git":
        return False
    main = gitdir.parents[2]
    return main != path.resolve() and main.is_relative_to(root.resolve())


class _Walker:
    def __init__(self, root: Path, home: Path, exclude: set[Path], selection: Selection):
        self.root = root
        self.home = home
        self.exclude = exclude
        self.selection = selection

    def add(self, path: Path) -> None:
        self.selection.paths.append(path)
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            self.selection.size += info.st_size

    def walk(
        self,
        directory: Path,
        repo: Repo | None,
        *,
        only_tracked: bool = False,
        with_secrets: bool = False,
        in_git_dir: bool = False,
    ) -> None:
        try:
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            self.selection.unreadable.append(directory)
            return
        if not in_git_dir and any(child.name == ".git" for child in children):
            repo = _load_repo(directory)
        for child in children:
            path = directory / child.name
            if path in self.exclude:
                continue
            is_dir = child.is_dir(follow_symlinks=False)
            if not (is_dir or child.is_file(follow_symlinks=False) or child.is_symlink()):
                continue
            if in_git_dir or (child.name == ".git" and not only_tracked):
                self.add(path)
                if is_dir:
                    self.walk(path, None, in_git_dir=True)
                continue
            if is_dir and _is_redundant_worktree(path, self.root):
                self.selection.skipped_worktrees.append(path)
                continue

            tracked = repo is not None and path in repo.tracked
            holds_tracked = repo is not None and is_dir and path in repo.tracked_dirs
            if tracked and not is_dir:
                self.add(path)
                continue
            verdict = classify(path, home=self.home, is_dir=is_dir)
            if tracked or holds_tracked:
                self.add(path)
                self.walk(
                    path,
                    repo,
                    only_tracked=only_tracked or verdict is Verdict.SKIP,
                    with_secrets=with_secrets,
                )
                continue
            if only_tracked or verdict is Verdict.SKIP:
                continue
            ignored = (
                repo is not None
                and path not in repo.allowed
                and path not in repo.allowed_dirs
            )
            if verdict is Verdict.SECRET and not with_secrets:
                if not (ignored and is_dir):
                    self.selection.secrets.append(path)
                    self.selection.secret_repos[path] = repo
                continue
            if ignored or (is_dir and child.name in BUILD_DIRS):
                continue
            self.add(path)
            if is_dir:
                self.walk(path, repo, with_secrets=with_secrets)


def select(root: Path, *, home: Path, exclude: Sequence[Path] = ()) -> Selection:
    """List what to archive under `root`."""
    selection = Selection()
    walker = _Walker(root, home, set(exclude), selection)
    walker.add(root)
    if root.is_dir() and not root.is_symlink():
        walker.walk(root, _enclosing_repo(root))
    return selection


def add_secrets(selection: Selection, *, home: Path) -> None:
    """Move the held-back secrets, with their contents, into `paths`."""
    if not selection.secrets:
        return
    walker = _Walker(selection.paths[0], home, set(), selection)
    for secret in selection.secrets:
        walker.add(secret)
        if secret.is_dir() and not secret.is_symlink():
            walker.walk(secret, selection.secret_repos[secret], with_secrets=True)
    selection.secrets = []
