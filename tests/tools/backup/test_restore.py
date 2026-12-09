from pathlib import Path

import io
import tarfile

import pytest
from toolr.testing import make_context

from tools.backup._restore import extract
from tools.backup.cli import bak, bak_update, restore


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    (tmp_path / "p").mkdir()
    (tmp_path / "p/same").write_text("same")
    (tmp_path / "p/edited").write_text("one")
    (tmp_path / "Backups").mkdir()
    return tmp_path


@pytest.fixture
def chain(home):
    """A full backup and two updates, named so that name order is not chain order."""
    full, first, second = (home / "Backups" / f"{n}.tar.zst" for n in ("zz-full", "mm-first", "aa-second"))
    bak(make_context(home), home / "p", output=full)
    (home / "p/edited").write_text("two")
    (home / "p/added").write_text("added")
    bak_update(make_context(home), full, output=first)
    (home / "p/edited").write_text("three")
    bak_update(make_context(home), first, output=second)
    return full, first, second


def contents(root: Path) -> dict[str, str]:
    return {p.name: p.read_text() for p in root.iterdir()}


@pytest.mark.parametrize("which", [0, 2], ids=["from the full backup", "from the last update"])
def test_restores_the_latest_state(home, chain, which):
    restore(make_context(home), chain[which], home / "out")
    assert contents(home / "out/p") == {"same": "same", "edited": "three", "added": "added"}
    assert [p.name for p in (home / "out").iterdir()] == ["p"]


def test_restores_up_to_a_middle_update(home, chain):
    restore(make_context(home), chain[1], home / "out")
    assert contents(home / "out/p")["edited"] == "two"


def test_refuses_to_restore_over_existing_files(home, chain):
    (home / "out/p").mkdir(parents=True)
    (home / "out/p/edited").write_text("mine")
    with pytest.raises(SystemExit) as exc:
        restore(make_context(home), chain[0], home / "out")
    assert exc.value.code != 0
    assert contents(home / "out/p") == {"edited": "mine"}


def test_missing_link_extracts_nothing(home, chain):
    chain[1].unlink()
    with pytest.raises(SystemExit) as exc:
        restore(make_context(home), chain[2], home / "out")
    assert exc.value.code != 0
    assert not (home / "out").exists()


def test_symlinks_and_modes_survive_an_update(home):
    (home / "outside").write_text("untouched")
    (home / "p/link").symlink_to(home / "outside")
    (home / "p/was-link").symlink_to(home / "outside")
    (home / "p/same").chmod(0o666)
    (home / "p/edited").chmod(0o444)
    full, update = home / "Backups/full.tar.zst", home / "Backups/update.tar.zst"
    bak(make_context(home), home / "p", output=full)
    (home / "p/was-link").unlink()
    (home / "p/was-link").write_text("now a file")
    (home / "p/edited").chmod(0o644)
    (home / "p/edited").write_text("two")
    bak_update(make_context(home), full, output=update)
    restore(make_context(home), full, home / "out")
    assert (home / "out/p/link").readlink() == home / "outside"
    assert (home / "out/p/was-link").read_text() == "now a file"
    assert (home / "out/p/edited").read_text() == "two"
    assert (home / "out/p/same").stat().st_mode & 0o777 == 0o666
    assert (home / "outside").read_text() == "untouched"


@pytest.mark.parametrize("attack", ["dot-dot", "through a symlink"])
def test_crafted_archive_cannot_write_outside(tmp_path, attack):
    (tmp_path / "victim").mkdir()
    archive = tmp_path / "evil.tar.zst"
    with tarfile.open(archive, "w:zst") as tar:
        if attack == "through a symlink":
            link = tarfile.TarInfo("p/link")
            link.type, link.linkname = tarfile.SYMTYPE, str(tmp_path / "victim")
            tar.addfile(link)
        info = tarfile.TarInfo("../victim/pwned" if attack == "dot-dot" else "p/link/pwned")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    assert extract([archive], tmp_path / "out") is False
    assert not list((tmp_path / "victim").iterdir())
