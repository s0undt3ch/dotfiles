"""Pack a list of paths with the system tar."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tools.backup._index import INDEX_NAME


def suffix() -> str:
    """File extension for the compressor on this machine."""
    return ".tar.zst" if shutil.which("zstd") else ".tar.gz"


def _entry(name: str, data: bytes) -> bytes:
    """One tar member without the end-of-archive marker, so tar's output can follow it."""
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    return info.tobuf() + data + b"\0" * (-len(data) % tarfile.BLOCKSIZE)


def write_archive(root: Path, paths: Sequence[Path], output: Path, *, index: dict | None = None) -> int:
    """Archive exactly `paths`, named relative to the parent of `root`.

    Returns tar's exit code.
    """
    if output.exists():
        raise FileExistsError(output)
    compress = ["zstd", "-q", "-T0"] if shutil.which("zstd") else ["gzip"]
    partial = output.with_name(f"{output.name}.partial")
    with tempfile.NamedTemporaryFile() as names:
        for path in paths:
            names.write(b"./" + os.fsencode(path.relative_to(root.parent)) + b"\0")
        names.flush()
        command = ["tar", "-c", "-C", str(root.parent), "--no-recursion", "--acls", "--xattrs"]
        command += ["--null", "-T", names.name, "-f", "-"]
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with (
                os.fdopen(descriptor, "wb") as target,
                subprocess.Popen(command, stdout=subprocess.PIPE) as tar,
                subprocess.Popen(compress, stdin=subprocess.PIPE, stdout=target) as compressor,
            ):
                if index is not None:
                    compressor.stdin.write(_entry(INDEX_NAME, json.dumps(index).encode()))
                shutil.copyfileobj(tar.stdout, compressor.stdin)
            if compressor.returncode != 0:
                raise subprocess.CalledProcessError(compressor.returncode, compress)
            partial.rename(output)
        finally:
            partial.unlink(missing_ok=True)
    return tar.returncode
