"""Find the chain of backups and extract it."""

from __future__ import annotations

import os
import shutil
import tarfile
from collections.abc import Iterator, Sequence
from compression import zstd
from pathlib import Path, PurePosixPath

from toolr import current_context

from tools.backup._index import ARCHIVE_NAME, INDEX_NAME, read_index


def _archives_near(backup: Path) -> tuple[dict, dict[str, tuple[Path, dict]]]:
    """The index of `backup`, and every archive by id from its folder and ~/Backups."""
    index = read_index(backup)
    if not index:
        raise ValueError(f"no index in {backup}")
    found = {index["id"]: (backup, index)}
    # Copies of one backup share an id; the folder of the one named wins.
    for directory in (backup.parent, Path.home() / "Backups"):
        for path in sorted(directory.glob("*.tar.zst")):
            if other := read_index(path):
                found.setdefault(other["id"], (path, other))
            elif ARCHIVE_NAME.match(path.name):
                raise ValueError(f"cannot read {path}; move it away if it is not part of this backup")
    return index, found


def find_family(backup: Path) -> list[tuple[Path, dict]]:
    """Every restorable archive that shares a full backup with this one, oldest first.

    Unlike a chain, this keeps updates that branch from the same base.
    """
    index, found = _archives_near(backup)

    def restorable(step: dict) -> bool:
        while step["base"] is not None:
            if step["base"] not in found:
                return False
            step = found[step["base"]][1]
        return True

    family = [
        (path, other)
        for path, other in found.values()
        if other["full"] == index["full"] and other["source"] == index["source"] and restorable(other)
    ]
    return sorted(family, key=lambda entry: entry[1]["created"])


def find_chain(backup: Path) -> tuple[list[Path], str]:
    """Archives to extract, full backup first, and the path they were made from.

    A full backup brings in every update built on it. An update stops there.
    Raises ValueError if any link is missing or cannot be read.
    """
    index, found = _archives_near(backup)

    tip = index
    if index["base"] is None:
        family = [other for _, other in found.values() if other["full"] == index["id"]]
        tip = max(family, key=lambda other: other["created"])

    chain: list[Path] = []
    step = tip
    while True:
        path = found[step["id"]][0]
        if path in chain or step["source"] != index["source"]:
            raise ValueError(f"{path} does not belong in this chain")
        chain.append(path)
        if step["base"] is None:
            return chain[::-1], index["source"]
        if step["base"] not in found:
            raise ValueError(f"the backup that {path.name} builds on is missing")
        step = found[step["base"]][1]


def _remove_tree(path: Path) -> None:
    for directory, _, _ in os.walk(path):
        os.chmod(directory, os.stat(directory).st_mode | 0o700)
    shutil.rmtree(path)


def _clearing(archive: tarfile.TarFile, destination: Path, name: str) -> Iterator[tarfile.TarInfo]:
    """Check each member stays inside `name`, and clear what it replaces."""
    boundary = destination.resolve() / name
    for member in archive:
        if member.name == INDEX_NAME:
            continue
        parts = PurePosixPath(member.name).parts
        if not parts or parts[0] != name or ".." in parts:
            raise tarfile.TarError(f"unexpected entry {member.name}")
        target = destination.joinpath(*parts)
        if len(parts) > 1:
            if not target.parent.resolve().is_relative_to(boundary):
                raise tarfile.TarError(f"entry leaves the restored folder: {member.name}")
            # An earlier archive may have left it read-only; its own entry restores the mode.
            if target.parent.is_dir() and not os.access(target.parent, os.W_OK):
                target.parent.chmod(target.parent.stat().st_mode | 0o200)
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir() and not member.isdir():
            _remove_tree(target)
        yield member


def _keep_mode(member: tarfile.TarInfo, destination: str) -> tarfile.TarInfo:
    """The stdlib "tar" filter, without its change to permission bits."""
    return tarfile.tar_filter(member, destination).replace(mode=member.mode & 0o777, deep=False)


def extract(archives: Sequence[Path], destination: Path, name: str) -> bool:
    """Unpack each archive over the one before. False if any of it failed."""
    destination.mkdir(parents=True, exist_ok=True)
    for path in archives:
        try:
            with tarfile.open(path, "r:zst") as archive:
                members = _clearing(archive, destination, name)
                # errorlevel 2 makes a rejected or unwritable entry fail the restore.
                archive.errorlevel = 2
                archive.extractall(destination, members=members, filter=_keep_mode)
        except (OSError, tarfile.TarError, zstd.ZstdError) as error:
            current_context().error(f"{path.name}: {error}")
            return False
    return True
