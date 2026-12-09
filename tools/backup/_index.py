"""The index stored as the first entry of every archive."""

from __future__ import annotations

import json
import os
import re
import tarfile
import time
import uuid
from collections.abc import Sequence
from compression import zstd
from pathlib import Path

INDEX_NAME = "toolr-bak-index.json"
ARCHIVE_NAME = re.compile(r"^toolr-bak-\d{8}-\d{6}\.tar\.zst$")


def _key(path: Path, root: Path) -> str:
    return path.relative_to(root.parent).as_posix()


def _is_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _fingerprint(path: Path) -> list[int]:
    info = path.lstat()
    if _is_dir(path):
        return [info.st_mode]
    # ctime catches a replacement that kept the old size and mtime.
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def build_index(root: Path, paths: Sequence[Path], previous: dict | None) -> dict:
    """Describe everything selected, whether or not this archive carries it."""
    files = {}
    for path in paths:
        # An unreadable file stays out so that the next update tries it again.
        if not (path.is_symlink() or os.access(path, os.R_OK)):
            continue
        try:
            files[_key(path, root)] = _fingerprint(path)
        except OSError:
            continue
    identity = uuid.uuid4().hex
    return {
        "id": identity,
        "base": previous["id"] if previous else None,
        "full": previous["full"] if previous else identity,
        "created": time.time_ns(),
        "source": str(root),
        "files": files,
    }


def changed_paths(
    root: Path, paths: Sequence[Path], index: dict, previous: dict
) -> tuple[list[Path], int]:
    """Every directory plus new or changed files, and how many entries changed."""
    keep, count = [], 0
    for path in paths:
        key = _key(path, root)
        # Compared with what `index` records, so the two can never disagree.
        changed = key not in index["files"] or index["files"][key] != previous["files"].get(key)
        if changed or _is_dir(path):
            keep.append(path)
        count += changed
    return keep, count


def read_index(archive: Path) -> dict | None:
    """Read the index, decompressing no further than the first entry."""
    try:
        with tarfile.open(archive, "r|zst") as stream:
            member = stream.next()
            if member is None or member.name != INDEX_NAME:
                return None
            index = json.load(stream.extractfile(member))
            return index if "id" in index else None
    except (tarfile.TarError, zstd.ZstdError, EOFError, OSError, ValueError):
        return None
