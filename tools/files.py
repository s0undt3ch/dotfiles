"""Commands that work on files."""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

from toolr import Context, command_group
from toolr.types import AbsolutePath

from tools._backup._archive import suffix, write_archive
from tools._backup._selection import Selection, add_secrets, select

files = command_group("files", "File utilities", description="Commands that work on files.")

ARCHIVE_NAME = re.compile(r"-\d{8}-\d{6}\.tar\.(zst|gz)$")


@files.command
def bak(
    ctx: Context,
    path: AbsolutePath,
    *,
    output: AbsolutePath | None = None,
    dry_run: bool = False,
) -> None:
    """Back up a file or directory to a compressed archive.

    Leaves out junk, build output, gitignored files and most credentials.
    Files tracked by git are always included. The archive is not encrypted
    and includes `.ssh` and `.gnupg`.

    Args:
        path: What to back up.
        output: Archive to write. Defaults to a timestamped file in ~/Backups.
        dry_run: Show what would be included, and write nothing.
    """
    if not (path.exists() or path.is_symlink()):
        ctx.exit(1, f"no such path: {path}")
    home = Path.home()
    backups = home / "Backups"
    if output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = path.name.lstrip(".") or "root"
        output = backups / f"{name}-{stamp}{suffix()}"
    if output.exists():
        ctx.exit(1, f"refusing to overwrite: {output}")

    selection = select(path, home=home, exclude=_excluded(path, output, backups))
    _report(ctx, selection)
    if dry_run:
        _preview(ctx, path, selection)
        return
    if selection.secrets and sys.stdin.isatty():
        if ctx.prompt("Include these secrets?", expected_type=bool, default=False):
            add_secrets(selection, home=home)

    output.parent.mkdir(parents=True, exist_ok=True)
    if write_archive(path, selection.paths, output) != 0:
        ctx.exit(1, f"archive written, but tar reported errors: {output}")
    ctx.info(f"wrote {output} ({_human(output.stat().st_size)})")


def _excluded(path: Path, output: Path, backups: Path) -> list[Path]:
    excluded = [output]
    if not path.is_relative_to(backups):
        excluded.append(backups)
    if output.parent.is_dir():
        excluded += [p for p in output.parent.iterdir() if ARCHIVE_NAME.search(p.name)]
    return excluded


def _report(ctx: Context, selection: Selection) -> None:
    for title, paths in (
        ("Secrets, left out unless you say otherwise", selection.secrets),
        ("Worktrees skipped", selection.skipped_worktrees),
        ("Could not read", selection.unreadable),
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
