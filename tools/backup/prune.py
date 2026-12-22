"""Delete files that a backup already holds."""

from __future__ import annotations

import os
import stat
import tarfile
from collections.abc import Iterable, Sequence
from compression import zstd
from dataclasses import dataclass
from pathlib import Path

from toolr import Context, command
from toolr.types import AbsolutePath

from tools.backup._index import INDEX_NAME, _fingerprint, _key
from tools.backup._picker import Row, interactive, pick, printable
from tools.backup._restore import find_family
from tools.backup._size import human


@dataclass(frozen=True)
class Candidate:
    path: Path
    root: Path
    fingerprint: list[int]
    archive: Path | None
    """The newest archive holding this exact version. None if they only hold others."""


@command(group="files")
def prune(ctx: Context, backup: AbsolutePath, *paths: AbsolutePath) -> None:
    """Delete files that are already in a backup or one of its updates.

    Shows a checklist first. Files that changed since they were backed up start
    unticked. Files in no archive are not listed and never deleted. Folders go
    only when this leaves them empty.

    Args:
        backup: A full backup or one of its updates. Every update of the same full backup counts.
        paths: Files or folders to clean up.
    """
    if not paths:
        ctx.exit(1, "say which files or folders to clean up")
    if not backup.is_file():
        ctx.exit(1, f"no such backup: {backup}")
    if not interactive():
        ctx.exit(1, "the checklist needs a terminal")
    try:
        family = find_family(backup)
    except ValueError as error:
        ctx.exit(1, str(error))
    if not family:
        ctx.exit(1, f"the backup that {backup.name} builds on is missing")

    source = _unfollowed(Path(family[0][1]["source"]))
    roots = _roots(ctx, paths, source)
    found = _files(ctx, roots)
    try:
        candidates = _candidates(ctx, found, family, source)
    except (OSError, EOFError, tarfile.TarError, zstd.ZstdError) as error:
        ctx.exit(1, f"could not read every archive, so nothing was deleted: {error}")
    if len(found) > len(candidates):
        ctx.info(f"{len(found) - len(candidates)} files are in no archive and will be left alone")
    if not candidates:
        ctx.info("nothing to delete")
        return

    ticked = pick([_row(candidate, source) for candidate in candidates])
    if not ticked:
        ctx.info("nothing deleted")
        return
    chosen = [candidates[number] for number in sorted(ticked)]
    size = sum(candidate.fingerprint[0] for candidate in chosen)
    changed = sum(candidate.archive is None for candidate in chosen)
    warning = f" {changed} of them changed since the backup." if changed else ""
    question = f"Permanently delete {len(chosen)} files, {human(size)}?{warning}"
    if not ctx.prompt(question, expected_type=bool, default=False):
        ctx.info("nothing deleted")
        return

    deleted = [candidate for candidate in chosen if _delete(ctx, candidate)]
    _remove_empty_folders(deleted, source)
    ctx.info(f"deleted {len(deleted)} files, {human(sum(c.fingerprint[0] for c in deleted))}")
    if len(deleted) < len(chosen):
        ctx.exit(1, f"{len(chosen) - len(deleted)} files were not deleted")


def _unfollowed(path: Path) -> Path:
    """Resolve the folders above a path, but not the path itself when it is a link."""
    if path.name in ("", ".."):
        return path.resolve()
    return path.parent.resolve() / path.name


def _roots(ctx: Context, paths: Iterable[Path], source: Path) -> list[Path]:
    """The paths to clean up, without any that sit inside another."""
    roots: list[Path] = []
    for path in sorted({_unfollowed(path) for path in paths}):
        if not os.path.lexists(path):
            ctx.exit(1, f"no such path: {path}")
        if not path.is_relative_to(source):
            ctx.exit(1, f"{path} is outside what was backed up: {source}")
        if not any(path.is_relative_to(root) for root in roots):
            roots.append(path)
    return roots


def _files(ctx: Context, roots: Iterable[Path]) -> dict[Path, tuple[Path, list[int]]]:
    """Every file and link under the roots, with its root and fingerprint."""
    found = {}

    def unreadable(error: OSError) -> None:
        ctx.warn(f"could not read: {error.filename}")

    def add(path: Path, root: Path) -> None:
        try:
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                found[path] = (root, _fingerprint(path))
        except OSError as error:
            unreadable(error)

    for root in roots:
        if root.is_symlink() or not root.is_dir():
            add(root, root)
            continue
        for directory, subdirectories, files in os.walk(root, onerror=unreadable):
            subdirectories.sort()
            links = [name for name in subdirectories if os.path.islink(os.path.join(directory, name))]
            for name in sorted(files + links):
                add(Path(directory, name), root)
    return found


def _candidates(
    ctx: Context,
    found: dict[Path, tuple[Path, list[int]]],
    family: Sequence[tuple[Path, dict]],
    source: Path,
) -> list[Candidate]:
    keys = {path: _key(path, source) for path in found}
    wanted = set(keys.values())
    held = []
    for archive, index in family:
        if wanted.isdisjoint(index["files"]):
            continue
        ctx.info(f"reading {archive.name}")
        held.append((archive, index["files"], _held(archive, index["files"], wanted)))

    candidates = []
    for path, (root, fingerprint) in found.items():
        key = keys[path]
        holders = [(archive, files[key]) for archive, files, names in held if key in names]
        if holders:
            exact = [archive for archive, recorded in holders if recorded == fingerprint]
            candidates.append(Candidate(path, root, fingerprint, exact[-1] if exact else None))
    return candidates


def _held(archive: Path, files: dict[str, list[int]], wanted: set[str]) -> set[str]:
    """Which wanted files an archive really carries.

    The index is written first, so it also lists files that then failed to pack.
    """
    seen, held = set(), set()
    with tarfile.open(archive, "r|zst") as stream:
        for member in stream:
            key = member.name.removeprefix("./")
            if member.name == INDEX_NAME or member.isdir() or key not in files:
                continue
            if member.isreg() and member.size != files[key][0]:
                continue
            if member.islnk() and member.linkname.removeprefix("./") not in seen:
                continue
            seen.add(key)
            if key in wanted:
                held.add(key)
    return held


def _row(candidate: Candidate, source: Path) -> Row:
    if candidate.archive:
        note = candidate.archive.name.removeprefix("toolr-bak-").removesuffix(".tar.zst")
    else:
        note = "changed since backup"
    label = str(candidate.path.relative_to(source.parent))
    return Row(label, candidate.fingerprint[0], note, preselected=candidate.archive is not None)


def _delete(ctx: Context, candidate: Candidate) -> bool:
    shown = printable(str(candidate.path))
    try:
        # A folder swapped for a link would send the deletion somewhere else.
        if _unfollowed(candidate.path) != candidate.path or _fingerprint(candidate.path) != candidate.fingerprint:
            ctx.warn(f"changed since it was listed, or a hard link to it was deleted; kept: {shown}", markup=False)
            return False
        candidate.path.unlink()
    except OSError as error:
        ctx.error(f"could not delete {shown}: {error.strerror}", markup=False)
        return False
    return True


def _remove_empty_folders(deleted: Iterable[Candidate], source: Path) -> None:
    folders = set()
    for candidate in deleted:
        for folder in candidate.path.parents:
            if folder == source or not folder.is_relative_to(candidate.root):
                break
            folders.add(folder)
    for folder in sorted(folders, key=lambda path: len(path.parts), reverse=True):
        try:
            folder.rmdir()
        except OSError:
            continue
