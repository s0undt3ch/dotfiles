"""Pack a list of paths with the system tar."""

from __future__ import annotations

import json
import os
import shutil
import tarfile
import tempfile
from collections.abc import Sequence
from pathlib import Path

from toolr import current_context

from tools.backup._index import BASH, INDEX_NAME


def suffix() -> str:
    """File extension for the compressor on this machine."""
    return ".tar.zst" if shutil.which("zstd") else ".tar.gz"


def _entry(name: str, data: bytes) -> bytes:
    """One tar member without the end-of-archive marker, so tar's output can follow it."""
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    return info.tobuf() + data + b"\0" * (-len(data) % tarfile.BLOCKSIZE)


# Exit 100 means the compressor failed; otherwise the status is tar's.
PIPELINE = """
compress=$1 output=$2
shift 2
tar "$@" | $compress >> "$output"
status=("${PIPESTATUS[@]}")
[ "${status[1]}" -eq 0 ] || exit 100
exit "${status[0]}"
"""


def write_archive(root: Path, paths: Sequence[Path], output: Path, *, index: dict | None = None) -> int:
    """Archive exactly `paths`, named relative to the parent of `root`.

    Returns tar's exit code.
    """
    if output.exists():
        raise FileExistsError(output)
    ctx = current_context()
    compress = ["zstd", "-q", "-T0"] if shutil.which("zstd") else ["gzip"]
    partial = output.with_name(f"{output.name}.partial")
    with tempfile.NamedTemporaryFile() as names:
        for path in paths:
            names.write(b"./" + os.fsencode(path.relative_to(root.parent)) + b"\0")
        names.flush()
        tar = ["-c", "-C", str(root.parent), "--no-recursion", "--acls", "--xattrs"]
        tar += ["--null", "-T", names.name, "-f", "-"]
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as target:
                if index is not None:
                    # zstd and gzip both read concatenated streams as one.
                    frame = ctx.run(
                        *compress,
                        input=_entry(INDEX_NAME, json.dumps(index).encode()),
                        capture_output=True,
                        stream_output=False,
                        text=False,
                    )
                    if frame.returncode != 0:
                        raise RuntimeError(f"{compress[0]} failed")
                    target.write(frame.stdout.read())
            result = ctx.run(BASH, "-c", PIPELINE, "bash", " ".join(compress), str(partial), *tar)
            if result.returncode == 100:
                raise RuntimeError(f"{compress[0]} failed")
            partial.rename(output)
        finally:
            partial.unlink(missing_ok=True)
    return result.returncode
