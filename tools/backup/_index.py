"""The index stored as the first entry of every archive."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
from collections.abc import Sequence
from pathlib import Path

INDEX_NAME = "toolr-bak-index.json"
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


def read_index(archive: Path) -> dict | None:
    """Read the index, decompressing no further than the first entry."""
    program = "gzip" if archive.suffix == ".gz" else "zstd"
    if not shutil.which(program):
        return None
    with subprocess.Popen(
        [program, "-dc", str(archive)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as process:
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as stream:
                member = stream.next()
                if member is None or member.name != INDEX_NAME:
                    return None
                return json.load(stream.extractfile(member))
        except (tarfile.TarError, ValueError, OSError):
            return None
        finally:
            process.kill()
