"""The index stored as the first entry of every archive."""

from __future__ import annotations

import json
import os
import re
import shutil
import tarfile
from collections.abc import Sequence
from pathlib import Path

from toolr import current_context

INDEX_NAME = "toolr-bak-index.json"
# Not the `bash` on PATH: that may be a shim that needs the real HOME.
BASH = "/bin/bash"
ARCHIVE_NAME = re.compile(r"^toolr-bak-\d{8}-\d{6}\.tar\.(zst|gz)$")


def _key(path: Path, root: Path) -> str:
    return path.relative_to(root.parent).as_posix()


def _fingerprint(path: Path) -> list[int]:
    info = path.lstat()
    # ctime catches a replacement that kept the old size and mtime.
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _is_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def build_index(root: Path, paths: Sequence[Path], base: str | None) -> dict:
    """Describe every selected file, whether or not this archive carries it."""
    files = {}
    for path in paths:
        # An unreadable file stays out so that the next update tries it again.
        if _is_dir(path) or not (path.is_symlink() or os.access(path, os.R_OK)):
            continue
        try:
            files[_key(path, root)] = _fingerprint(path)
        except OSError:
            continue
    return {"source": str(root), "base": base, "files": files}


def changed_paths(root: Path, paths: Sequence[Path], previous: dict) -> tuple[list[Path], int]:
    """Directories plus new or changed files, and how many files that is."""
    keep, count = [], 0
    for path in paths:
        if _is_dir(path):
            keep.append(path)
            continue
        try:
            same = previous["files"].get(_key(path, root)) == _fingerprint(path)
        except OSError:
            same = False
        if not same:
            keep.append(path)
            count += 1
    return keep, count


def _head(program: str, archive: Path, count: int) -> bytes:
    """The first `count` decompressed bytes."""
    result = current_context().run(
        BASH, "-c", '"$1" -dc -- "$2" 2>/dev/null | head -c "$3"',
        "bash", program, str(archive), str(count),
        capture_output=True, stream_output=False, text=False,
    )
    return result.stdout.read()


def read_index(archive: Path) -> dict | None:
    """Read the index, decompressing no further than the first entry."""
    program = "gzip" if archive.suffix == ".gz" else "zstd"
    if not shutil.which(program):
        return None
    header = _head(program, archive, tarfile.BLOCKSIZE)
    try:
        member = tarfile.TarInfo.frombuf(header, tarfile.ENCODING, "surrogateescape")
        if member.name != INDEX_NAME:
            return None
        end = tarfile.BLOCKSIZE + member.size
        return json.loads(_head(program, archive, end)[tarfile.BLOCKSIZE : end])
    except (tarfile.TarError, ValueError):
        return None
