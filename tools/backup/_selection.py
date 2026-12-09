"""Walk a tree and list what goes into the archive."""

from __future__ import annotations

import os
import stat
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from toolr import current_context

from tools.backup._rules import BUILD_DIRS, Verdict, classify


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
    git_failed: list[Path] = field(default_factory=list)
    size: int = 0
    secret_repos: dict[Path, Repo | None] = field(default_factory=dict, repr=False)


def _git(cwd: Path, *args: str) -> tuple[int, bytes]:
    # fsmonitor is a program named by the repository's own config.
    result = current_context().run(
        "git", "-c", "core.fsmonitor=false", "-C", str(cwd), *args,
        capture_output=True, stream_output=False, text=False,
    )
    return result.returncode, result.stdout.read()


def _normal(path: Path) -> Path:
    """The form to compare in: macOS git reports composed names, the disk may not."""
    if sys.platform != "darwin":
        return path
    return Path(unicodedata.normalize("NFC", str(path)))


def _ls_files(cwd: Path, *args: str) -> set[Path] | None:
    status, output = _git(cwd, "ls-files", "-z", *args)
    if status != 0:
        return None
    return {_normal(cwd / os.fsdecode(name)) for name in output.split(b"\0") if name}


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
    top = _normal(top)
    return Repo(tracked, _parents(tracked, top), allowed, _parents(allowed, top))


def _enclosing_repo(root: Path, selection: Selection) -> Repo | None:
    # A path the user names is backed up even if an outer repository ignores it.
    if _git(root, "rev-parse", "--is-inside-work-tree")[1].strip() != b"true":
        return None
    if _git(root, "check-ignore", "-q", ".")[0] == 0:
        return None
    repo = _load_repo(root)
    # A repository at `root` itself is reported by the walk.
    if repo is None and not (root / ".git").exists():
        selection.git_failed.append(root)
    return repo


def _main_git_dir(path: Path, root: Path) -> Path | None:
    """For a linked worktree of a repository inside `root`, that repository's `.git`."""
    try:
        text = (path / ".git").read_text(errors="surrogateescape").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    gitdir = (path / text.removeprefix("gitdir:").strip()).resolve()
    if gitdir.parent.name != "worktrees" or gitdir.parent.parent.name != ".git":
        return None
    main = gitdir.parents[2]
    if main == path.resolve() or not main.is_relative_to(root.resolve()):
        return None
    return root / main.relative_to(root.resolve()) / ".git"


class _Walker:
    def __init__(self, root: Path, home: Path, exclude: set[Path], selection: Selection):
        self.root = root
        self.home = home
        self.exclude = exclude
        self.selection = selection
        self.worktrees: list[tuple[Path, Path, Repo | None]] = []

    def add(self, path: Path) -> bool:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            if path.parent not in self.selection.unreadable:
                self.selection.unreadable.append(path.parent)
            return False
        self.selection.paths.append(path)
        if stat.S_ISREG(info.st_mode):
            self.selection.size += info.st_size
        return True

    def settle_worktrees(self) -> None:
        """Skip a worktree only if its main repository did get selected."""
        while self.worktrees:
            selected = set(self.selection.paths)
            pending, self.worktrees = self.worktrees, []
            missing = [entry for entry in pending if entry[1] not in selected]
            self.selection.skipped_worktrees += [p for p, main, _ in pending if main in selected]
            for path, _, repo in missing:
                if self.add(path):
                    self.walk(path, repo)

    def walk(
        self,
        directory: Path,
        repo: Repo | None,
        *,
        only_tracked: bool = False,
        with_secrets: bool = False,
        in_git_dir: bool = False,
        in_secret_dir: bool = False,
    ) -> None:
        try:
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            self.selection.unreadable.append(directory)
            return
        if not in_git_dir and any(child.name == ".git" for child in children):
            repo = _load_repo(directory)
            if repo is None:
                self.selection.git_failed.append(directory)
        for child in children:
            path = directory / child.name
            if path in self.exclude:
                continue
            is_dir = child.is_dir(follow_symlinks=False)
            if not (is_dir or child.is_file(follow_symlinks=False) or child.is_symlink()):
                continue
            if in_git_dir or (child.name == ".git" and not only_tracked):
                if self.add(path) and is_dir:
                    self.walk(path, None, in_git_dir=True)
                continue

            key = _normal(path)
            tracked = repo is not None and key in repo.tracked
            holds_tracked = repo is not None and is_dir and key in repo.tracked_dirs
            if tracked and not is_dir:
                self.add(path)
                continue
            verdict = classify(path, home=self.home, is_dir=is_dir)
            if in_secret_dir and verdict is Verdict.KEEP:
                verdict = Verdict.SECRET
            if tracked or holds_tracked:
                if self.add(path):
                    self.walk(
                        path,
                        repo,
                        only_tracked=only_tracked or verdict is Verdict.SKIP,
                        with_secrets=with_secrets,
                        in_secret_dir=verdict is Verdict.SECRET,
                    )
                continue
            if only_tracked or verdict is Verdict.SKIP:
                continue
            ignored = (
                repo is not None
                and key not in repo.allowed
                and key not in repo.allowed_dirs
            )
            if verdict is Verdict.SECRET and not with_secrets:
                if not (ignored and is_dir):
                    self.selection.secrets.append(path)
                    self.selection.secret_repos[path] = repo
                continue
            if ignored or (is_dir and child.name in BUILD_DIRS):
                continue
            main = _main_git_dir(path, self.root) if is_dir else None
            if main:
                self.worktrees.append((path, main, repo))
                continue
            if self.add(path) and is_dir:
                self.walk(path, repo, with_secrets=with_secrets)


def select(root: Path, *, home: Path, exclude: Sequence[Path] = ()) -> Selection:
    """List what to archive under `root`."""
    selection = Selection()
    walker = _Walker(root, home, set(exclude), selection)
    walker.add(root)
    if root.is_dir() and not root.is_symlink():
        walker.walk(root, _enclosing_repo(root, selection))
        walker.settle_worktrees()
    return selection


def add_secrets(selection: Selection, *, home: Path) -> None:
    """Move the held-back secrets, with their contents, into `paths`."""
    if not selection.secrets:
        return
    walker = _Walker(selection.paths[0], home, set(), selection)
    for secret in selection.secrets:
        if walker.add(secret) and secret.is_dir() and not secret.is_symlink():
            walker.walk(secret, selection.secret_repos[secret], with_secrets=True)
    walker.settle_worktrees()
    selection.secrets = []
