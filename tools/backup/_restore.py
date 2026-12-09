"""Find the chain of backups and extract it."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from toolr import current_context

from tools.backup._index import INDEX_NAME, read_index


def find_chain(backup: Path) -> tuple[list[Path], str]:
    """Archives to extract, full backup first, and the path they were made from.

    A full backup brings in every update built on it. An update stops there.
    Raises ValueError if any link is missing.
    """
    directories = {backup.parent, Path.home() / "Backups"}
    indexes = {}
    for directory in directories:
        if directory.is_dir():
            for path in directory.glob("*.tar.*"):
                if path.suffix in (".zst", ".gz") and (index := read_index(path)):
                    indexes[path.name] = (path, index)
    index = read_index(backup)
    if not index:
        raise ValueError(f"no index in {backup}")
    indexes[backup.name] = (backup, index)

    tip = backup.name
    if index["base"] is None:
        descendants = [name for name in indexes if _descends(indexes, name, backup.name)]
        if descendants:
            tip = max(descendants, key=lambda name: indexes[name][0].stat().st_mtime_ns)

    chain: list[Path] = []
    name = tip
    while name is not None:
        if name not in indexes:
            raise ValueError(f"missing backup in the chain: {name}")
        path, found = indexes[name]
        if path in chain:
            raise ValueError(f"backups refer to each other: {name}")
        chain.append(path)
        name = found["base"]
    return chain[::-1], index["source"]


def _descends(indexes: dict, name: str, ancestor: str) -> bool:
    seen = set()
    while name in indexes and name not in seen:
        seen.add(name)
        name = indexes[name][1]["base"]
        if name == ancestor:
            return True
    return False


def extract(archives: Sequence[Path], destination: Path) -> bool:
    """Unpack each archive over the one before. False if tar failed."""
    destination.mkdir(parents=True, exist_ok=True)
    for archive in archives:
        command = ["tar", "-x", "-p", "--acls", "--xattrs", "--exclude", INDEX_NAME]
        result = current_context().run(*command, "-f", str(archive), "-C", str(destination))
        if result.returncode != 0:
            return False
    return True
