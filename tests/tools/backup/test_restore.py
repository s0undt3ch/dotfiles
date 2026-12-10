from pathlib import Path

import io
import os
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
    written(bak, home / "p", full)
    (home / "p/edited").write_text("two")
    (home / "p/added").write_text("added")
    written(bak_update, full, first)
    (home / "p/edited").write_text("three")
    written(bak_update, first, second)
    return full, first, second


def written(command, target: Path, archive: Path) -> None:
    """Run a command, then give its archive the name the test wants."""
    before = set(archive.parent.iterdir())
    context = make_context(archive.parent.parent)
    if command is bak:
        bak(context, target, output=archive.parent)
    else:
        bak_update(context, target)
    (made,) = set(archive.parent.iterdir()) - before
    made.rename(archive)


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


@pytest.mark.parametrize("which", [0, 2], ids=["from the full backup", "from the last update"])
def test_missing_link_extracts_nothing(home, chain, which):
    chain[1].unlink()
    with pytest.raises(SystemExit) as exc:
        restore(make_context(home), chain[which], home / "out")
    assert exc.value.code != 0
    assert not (home / "out").exists()


def test_symlinks_and_modes_survive_an_update(home):
    (home / "outside").write_text("untouched")
    (home / "p/link").symlink_to(home / "outside")
    (home / "p/was-link").symlink_to(home / "outside")
    (home / "p/same").chmod(0o666)
    (home / "p/edited").chmod(0o444)
    full, update = home / "Backups/full.tar.zst", home / "Backups/update.tar.zst"
    written(bak, home / "p", full)
    (home / "p/was-link").unlink()
    (home / "p/was-link").write_text("now a file")
    (home / "p/edited").chmod(0o644)
    (home / "p/edited").write_text("two")
    written(bak_update, full, update)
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
    assert extract([archive], tmp_path / "out", "p") is False
    assert not list((tmp_path / "victim").iterdir())


def test_copying_archives_does_not_change_the_order(home, chain):
    os.utime(chain[1], ns=(2**62, 2**62))
    restore(make_context(home), chain[0], home / "out")
    assert contents(home / "out/p")["edited"] == "three"


def test_renamed_full_backup_still_finds_its_updates(home, chain):
    renamed = chain[0].rename(chain[0].with_name("laptop.tar.zst"))
    restore(make_context(home), renamed, home / "out")
    assert contents(home / "out/p")["edited"] == "three"


def test_damaged_backup_in_the_folder_stops_the_restore(home, chain):
    (home / "Backups/toolr-bak-20000101-000000.tar.zst").write_bytes(b"truncated")
    with pytest.raises(SystemExit) as exc:
        restore(make_context(home), chain[0], home / "out")
    assert exc.value.code != 0
    assert not (home / "out").exists()


@pytest.mark.parametrize("member", ["./.bashrc", "./p/up/.bashrc"])
def test_archive_cannot_write_beside_the_restored_folder(tmp_path, member):
    archive = tmp_path / "evil.tar.zst"
    with tarfile.open(archive, "w:zst") as tar:
        link = tarfile.TarInfo("./p/up")
        link.type, link.linkname = tarfile.SYMTYPE, ".."
        tar.addfile(link)
        info = tarfile.TarInfo(member)
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    assert extract([archive], tmp_path / "out", "p") is False
    assert not (tmp_path / "out/.bashrc").exists()


def test_type_changes_and_read_only_dirs_restore(home):
    p = home / "p"
    (p / "dir-to-file").mkdir()
    (p / "dir-to-file/x").write_text("x")
    (p / "link-to-dir").symlink_to("same")
    (p / "ro").mkdir()
    (p / "ro/a").write_text("a")
    (p / "ro").chmod(0o555)
    full, update = home / "Backups/full.tar.zst", home / "Backups/update.tar.zst"
    written(bak, p, full)
    (p / "dir-to-file/x").unlink()
    (p / "dir-to-file").rmdir()
    (p / "dir-to-file").write_text("file now")
    (p / "link-to-dir").unlink()
    (p / "link-to-dir").mkdir()
    (p / "link-to-dir/y").write_text("y")
    (p / "ro").chmod(0o755)
    (p / "ro/a").write_text("a2")
    (p / "ro/b").write_text("b")
    (p / "ro").chmod(0o555)
    written(bak_update, full, update)
    restore(make_context(home), full, home / "out")
    out = home / "out/p"
    assert (out / "dir-to-file").read_text() == "file now"
    assert (out / "link-to-dir/y").read_text() == "y"
    assert (out / "ro/a").read_text() == "a2" and (out / "ro/b").read_text() == "b"
    assert (out / "ro").stat().st_mode & 0o777 == 0o555
    for ro in (p / "ro", out / "ro"):
        ro.chmod(0o755)
