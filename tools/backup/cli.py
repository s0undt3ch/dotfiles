"""Commands that work on files."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

from toolr import Context, command_group
from toolr.types import AbsolutePath, WritableDirectoryPath

from tools.backup._archive import SUFFIX, write_archive
from tools.backup._index import ARCHIVE_NAME, build_index, changed_paths, read_index
from tools.backup._restore import extract, find_chain
from tools.backup._selection import Selection, add_secrets, select

files = command_group("files", "File utilities", description="Commands that work on files.")


@files.command
def bak(
    ctx: Context,
    path: AbsolutePath,
    *,
    output: WritableDirectoryPath | None = None,
    dry_run: bool = False,
) -> None:
    """Back up a file or directory to a compressed archive.

    Leaves out junk, build output, gitignored files and most credentials.
    Files tracked by git are always included. The archive is not encrypted
    and includes `.ssh` and `.gnupg`.

    Args:
        path: What to back up.
        output: Existing folder to write the archive into. Defaults to ~/Backups.
        dry_run: Show what would be included, and write nothing.
    """
    _back_up(ctx, path, output=output, dry_run=dry_run)


@files.command
def bak_update(
    ctx: Context,
    backup: AbsolutePath,
    *,
    output: WritableDirectoryPath | None = None,
    dry_run: bool = False,
) -> None:
    """Pack what is new or changed since an earlier backup.

    The earlier backup says what was backed up. To restore, extract the full
    backup and then each update in order. Deleted files are not removed.

    Args:
        backup: The most recent backup or update to build on.
        output: Existing folder to write the archive into. Defaults to ~/Backups.
        dry_run: Show what changed, and write nothing.
    """
    if not backup.is_file():
        ctx.exit(1, f"no such backup: {backup}")
    index = read_index(backup)
    if not index:
        ctx.exit(1, f"no index in {backup}")
    _back_up(ctx, Path(index["source"]), output=output, dry_run=dry_run, previous=(backup, index))


@files.command
def restore(ctx: Context, backup: AbsolutePath, destination: AbsolutePath) -> None:
    """Restore a backup, applying its updates in order.

    Given a full backup, every update built on it is applied. Given an update,
    the restore stops there. Files deleted between backups come back.

    Args:
        backup: A full backup or one of its updates.
        destination: Folder to restore into. It must not already hold what was backed up.
    """
    if not backup.is_file():
        ctx.exit(1, f"no such backup: {backup}")
    try:
        archives, source = find_chain(backup)
    except ValueError as error:
        ctx.exit(1, str(error))
    target = destination / Path(source).name
    if target.exists() or target.is_symlink():
        ctx.exit(1, f"refusing to restore over: {target}")
    for archive in archives:
        ctx.info(f"extracting {archive.name}")
    if not extract(archives, destination, target.name):
        ctx.exit(1, f"restore is incomplete: {target}")
    ctx.info(f"restored {target}")


def _back_up(
    ctx: Context,
    path: Path,
    *,
    output: Path | None,
    dry_run: bool,
    previous: tuple[Path, dict] | None = None,
) -> None:
    if not (path.exists() or path.is_symlink()):
        ctx.exit(1, f"no such path: {path}")
    if path.is_symlink() and path.exists():
        path = path.resolve()
    home = Path.home()
    backups = home / "Backups"
    archive = _new_archive(output or backups)

    selection = select(path, home=home, exclude=_excluded(path, archive, backups))
    _report(ctx, selection)
    if not dry_run and selection.secrets and sys.stdin.isatty():
        if ctx.prompt("Include these secrets?", expected_type=bool, default=False):
            add_secrets(selection, home=home)

    index = build_index(path, selection.paths, previous[1] if previous else None)
    paths = selection.paths
    if previous:
        paths, count = changed_paths(path, selection.paths, index, previous[1])
        ctx.info(f"{count} new or changed since {previous[0].name}")
        if not count:
            return
    if dry_run:
        _preview(ctx, path, selection)
        return

    archive.parent.mkdir(parents=True, exist_ok=True)
    failed = write_archive(path, paths, archive, index=index)
    if failed:
        ctx.exit(1, f"archive written, but {failed} paths could not be archived: {archive}")
    ctx.info(f"wrote {archive} ({_human(archive.stat().st_size)})")


def _new_archive(directory: Path) -> Path:
    when = datetime.now()
    while True:
        archive = directory / f"toolr-bak-{when:%Y%m%d-%H%M%S}{SUFFIX}"
        if not (archive.exists() or archive.is_symlink()):
            return archive
        when += timedelta(seconds=1)


def _excluded(path: Path, archive: Path, backups: Path) -> list[Path]:
    excluded = [archive]
    if not path.is_relative_to(backups):
        excluded.append(backups)
    if archive.parent.is_dir():
        excluded += [p for p in archive.parent.iterdir() if ARCHIVE_NAME.search(p.name)]
    return excluded


def _report(ctx: Context, selection: Selection) -> None:
    for title, paths in (
        ("Secrets, left out unless you say otherwise", selection.secrets),
        ("Worktrees skipped", selection.skipped_worktrees),
        ("Could not read", selection.unreadable),
        ("git failed, so .gitignore and tracked files were not honoured in", selection.git_failed),
    ):
        if paths:
            ctx.info(f"{title}:")
            for found in paths:
                ctx.info(f"  {found}")


def _preview(ctx: Context, path: Path, selection: Selection) -> None:
    ctx.info(f"{len(selection.paths)} entries, {_human(selection.size)} before compression")
    for entry in selection.paths:
        if entry.parent == path:
            ctx.info(f"  {entry.name}")


def _human(size: float) -> str:
    for unit in ("B", "KiB", "MiB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"
