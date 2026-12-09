"""Pack a list of paths into a zstd-compressed tar."""

from __future__ import annotations

import io
import json
import os
import tarfile
from collections.abc import Sequence
from compression import zstd
from pathlib import Path
from typing import BinaryIO

from toolr import current_context

from tools.backup._index import INDEX_NAME

SUFFIX = ".tar.zst"


class _Exactly:
    """Reads exactly `size` bytes: a file that shrinks mid-copy would corrupt the archive."""

    def __init__(self, source: BinaryIO, size: int):
        self.source, self.left, self.short = source, size, False

    def read(self, count: int) -> bytes:
        count = min(count, self.left)
        data = self.source.read(count)
        if len(data) < count:
            self.short = True
            data += b"\0" * (count - len(data))
        self.left -= count
        return data


def _add(archive: tarfile.TarFile, path: Path, name: str) -> None:
    info = archive.gettarinfo(path, name)
    if info is None:
        return
    if not info.isreg():
        archive.addfile(info)
        return
    with path.open("rb") as source:
        content = _Exactly(source, info.size)
        archive.addfile(info, content)
    if content.short:
        raise OSError("file shrank while being read")


def write_archive(root: Path, paths: Sequence[Path], output: Path, *, index: dict | None = None) -> int:
    """Archive exactly `paths`, named relative to the parent of `root`.

    Returns the number of paths that could not be archived.
    """
    if output.exists():
        raise FileExistsError(output)
    partial = output.with_name(f"{output.name}.partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    failed = 0
    try:
        options = {zstd.CompressionParameter.nb_workers: os.cpu_count() or 1}
        with os.fdopen(descriptor, "wb") as target:
            with tarfile.open(fileobj=target, mode="w:zst", options=options) as archive:
                if index is not None:
                    data = json.dumps(index).encode()
                    info = tarfile.TarInfo(INDEX_NAME)
                    info.size, info.mode = len(data), 0o600
                    archive.addfile(info, io.BytesIO(data))
                for path in paths:
                    try:
                        _add(archive, path, f"./{path.relative_to(root.parent)}")
                    except OSError as error:
                        current_context().warn(f"could not archive {path}: {error}")
                        failed += 1
        partial.rename(output)
    finally:
        partial.unlink(missing_ok=True)
    return failed
