import stat
import subprocess

import pytest

from tools.backup._archive import SUFFIX, write_archive


def test_roundtrip_keeps_odd_names_and_modes(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    files = [root / "-dash", root / "with space", root / "new\nline"]
    for f in files:
        f.write_text("x")
    files[0].chmod(0o750)
    (root / "unlisted").write_text("x")
    out = tmp_path / f"b{SUFFIX}"
    assert write_archive(root, [root, *files], out) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    dest = tmp_path / "dest"
    dest.mkdir()
    subprocess.run(["tar", "-xpf", str(out), "-C", str(dest)], check=True)
    assert sorted(p.name for p in (dest / "root").iterdir()) == sorted(f.name for f in files)
    assert stat.S_IMODE((dest / "root/-dash").stat().st_mode) == 0o750


def test_refuses_existing_output(tmp_path):
    (tmp_path / "f").write_text("x")
    out = tmp_path / "b"
    out.write_text("keep me")
    with pytest.raises(FileExistsError):
        write_archive(tmp_path / "f", [tmp_path / "f"], out)
    assert out.read_text() == "keep me"


def test_tar_that_cannot_start_does_not_hang(tmp_path):
    (tmp_path / "f").write_text("x")
    assert write_archive(tmp_path / "f", [tmp_path / "missing"], tmp_path / "b.tar.zst") != 0
