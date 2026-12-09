from pathlib import Path

import pytest
from toolr.testing import make_context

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
