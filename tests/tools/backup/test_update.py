import os
import subprocess
from pathlib import Path

import pytest
from toolr.testing import make_context

from tools.backup._index import INDEX_NAME, read_index
from tools.backup.cli import bak, bak_update


def listing(archive: Path) -> list[str]:
    result = subprocess.run(["tar", "-tf", str(archive)], check=True, capture_output=True, text=True)
    return result.stdout.splitlines()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    (tmp_path / "p/sub").mkdir(parents=True)
    (tmp_path / "p/same").write_text("same")
    (tmp_path / "p/sub/edited").write_text("one")
    return tmp_path


def run(home: Path, stamp: str, command, target: Path) -> Path | None:
    """Run a command, then give its archive a fixed older name so runs don't collide."""
    backups = home / "Backups"
    before = set(backups.glob("*")) if backups.exists() else set()
    command(make_context(home), target)
    new = set(backups.glob("*")) - before
    if not new:
        return None
    (archive,) = new
    return archive.rename(backups / f"toolr-bak-{stamp}{''.join(archive.suffixes)}")


@pytest.fixture
def full(home):
    return run(home, "20000101-000000", bak, home / "p")


def test_index_is_first_entry(home, full):
    assert listing(full)[0] == INDEX_NAME
    index = read_index(full)
    assert index["source"] == str(home / "p")
    assert {"p/same", "p/sub/edited"} <= set(index["files"])


def test_update_takes_the_source_from_the_backup(home, full):
    (home / "p/sub/edited").write_text("two!")
    (home / "p/added").write_text("new")
    second = run(home, "20000102-000000", bak_update, full)
    names = listing(second)
    assert "./p/sub/edited" in names and "./p/added" in names
    assert "./p/same" not in names
    assert "p/same" in read_index(second)["files"]
    assert read_index(second)["base"] == read_index(full)["id"]


def test_update_an_increment(home, full):
    (home / "p/added").write_text("new")
    second = run(home, "20000102-000000", bak_update, full)
    (home / "p/more").write_text("more")
    names = listing(run(home, "20000103-000000", bak_update, second))
    assert "./p/more" in names and "./p/added" not in names


def test_same_size_and_mtime_replacement_is_noticed(home, full):
    target = home / "p/same"
    old = target.stat()
    target.write_text("SAME")
    os.utime(target, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert "./p/same" in listing(run(home, "20000102-000000", bak_update, full))


def test_nothing_changed_writes_nothing(home, full):
    assert run(home, "20000102-000000", bak_update, full) is None


@pytest.mark.parametrize("case", ["no such backup", "not an archive", "source gone"])
def test_refusals(home, full, case):
    junk = home / "junk.tar.zst"
    junk.write_bytes(b"not an archive")
    backup = {"no such backup": home / "nope.tar.zst", "not an archive": junk, "source gone": full}[case]
    if case == "source gone":
        (home / "p").rename(home / "moved")
    with pytest.raises(SystemExit) as exc:
        bak_update(make_context(home), backup)
    assert exc.value.code != 0
    assert list((home / "Backups").iterdir()) == [full]


def test_file_edited_during_an_update_is_caught_by_the_next(home, full, monkeypatch):
    import tools.backup.cli as cli

    (home / "p/added").write_text("new")
    edited = []

    def then_edit(real):
        def wrapper(*args, **kwargs):
            result = real(*args, **kwargs)
            if not edited:
                edited.append((home / "p/same").write_text("edited while packing"))
            return result

        return wrapper

    with monkeypatch.context() as patch:
        patch.setattr(cli, "build_index", then_edit(cli.build_index))
        patch.setattr(cli, "changed_paths", then_edit(cli.changed_paths))
        second = run(home, "20000102-000000", bak_update, full)
    third = run(home, "20000103-000000", bak_update, second)
    assert "./p/same" in listing(second) or "./p/same" in listing(third)


@pytest.mark.parametrize("change", ["new empty dir", "chmod dir"])
def test_directory_only_changes_are_backed_up(home, full, change):
    if change == "chmod dir":
        (home / "p/sub").chmod(0o700)
    else:
        (home / "p/empty").mkdir()
    assert run(home, "20000102-000000", bak_update, full)


def test_update_is_written_next_to_the_backup_it_builds_on(home):
    (home / "elsewhere").mkdir()
    bak(make_context(home), home / "p", output=home / "elsewhere")
    (full,) = (home / "elsewhere").iterdir()
    (home / "p/added").write_text("new")
    bak_update(make_context(home), full)
    assert len(list((home / "elsewhere").iterdir())) == 2
    assert not (home / "Backups").exists()
