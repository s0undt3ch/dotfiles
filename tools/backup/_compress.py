"""Run by tar as its compressor: stdin to zstd on stdout, with an optional entry first."""

from __future__ import annotations

import os
import shutil
import sys
import tarfile
from compression import zstd
from pathlib import Path


def entry(name: str, data: bytes) -> bytes:
    """One tar member without the end-of-archive marker, so tar's output can follow it."""
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    return info.tobuf() + data + b"\0" * (-len(data) % tarfile.BLOCKSIZE)


def main(first: list[str]) -> None:
    out = sys.stdout.buffer
    if first:
        name, path = first
        # A separate frame; zstd reads concatenated frames as one stream.
        out.write(zstd.compress(entry(name, Path(path).read_bytes())))
    options = {zstd.CompressionParameter.nb_workers: os.cpu_count() or 1}
    with zstd.open(out, "wb", options=options) as compressed:
        shutil.copyfileobj(sys.stdin.buffer, compressed, 1024 * 1024)


if __name__ == "__main__":
    main(sys.argv[1:])
