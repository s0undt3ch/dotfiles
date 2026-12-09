"""Pack a list of paths with the system tar, compressed with zstd."""

from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from toolr import current_context

from tools.backup._index import INDEX_NAME

SUFFIX = ".tar.zst"
COMPRESSOR = Path(__file__).with_name("_compress.py")


def write_archive(root: Path, paths: Sequence[Path], output: Path, *, index: dict | None = None) -> int:
    """Archive exactly `paths`, named relative to the parent of `root`.

    Returns tar's exit code.
    """
    if output.exists():
        raise FileExistsError(output)
    partial = output.with_name(f"{output.name}.partial")
    with tempfile.TemporaryDirectory() as scratch:
        names = Path(scratch, "names")
        names.write_bytes(b"".join(b"./" + os.fsencode(p.relative_to(root.parent)) + b"\0" for p in paths))
        compress = [sys.executable, str(COMPRESSOR)]
        if index is not None:
            Path(scratch, "index").write_text(json.dumps(index))
            compress += [INDEX_NAME, str(Path(scratch, "index"))]
        # tar writes into this file, so its mode is set before there is anything to read.
        os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        try:
            result = current_context().run(
                "tar", "-c", "-C", str(root.parent), "--no-recursion", "--acls", "--xattrs",
                "--use-compress-program", shlex.join(compress),
                "--null", "-T", str(names), "-f", str(partial),
            )
            partial.rename(output)
        finally:
            partial.unlink(missing_ok=True)
    return result.returncode
