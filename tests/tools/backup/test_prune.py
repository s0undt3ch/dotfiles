import os
from pathlib import Path

import pytest
from toolr.testing import make_context

from tools.backup import prune as module
from tools.backup._archive import write_archive
from tools.backup._index import build_index, read_index
from tools.backup._picker import Checklist, Row
from tools.backup.prune import prune


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(module, "interactive", lambda: True)
    root = tmp_path.resolve() / "p"
    (root / "sub").mkdir(parents=True)
    for name in ("same", "edited", "sub/deep"):
        (root / name).write_text(name)
    return root


def pack(root: Path, day: int, previous: Path | None = None) -> Path:
    paths = [root, *sorted(root.rglob("*"))]
    index = build_index(root, paths, read_index(previous) if previous else None)
    archive = root.parent / f"toolr-bak-200001{day:02}-000000.tar.zst"
    assert write_archive(root, paths, archive, index=index) == 0
    return archive


@pytest.fixture
def shown(monkeypatch):
    """Accept the checklist as it first appears, and record its rows."""
    rows: list[Row] = []

    def accept(offered):
        rows.extend(offered)
        return Checklist(offered).ticked

    monkeypatch.setattr(module, "pick", accept)
    return rows


def run(root: Path, backup: Path, *paths: Path, answer: str = "y\n") -> None:
    prune(make_context(root.parent, prompt_input=answer), backup, *paths)


def test_deletes_only_unchanged_backed_up_files(project, shown):
    full = pack(project, 1)
    (project / "edited").write_text("newer content")
    (project / "new").write_text("new")
    run(project, full, project)
    assert {row.label: row.preselected for row in shown} == {
        "p/same": True, "p/edited": False, "p/sub/deep": True,
    }
    assert sorted(path.name for path in project.iterdir()) == ["edited", "new"]


def test_sibling_updates_both_count(project, shown):
    full = pack(project, 1)
    (project / "first").write_text("1")
    pack(project, 2, full)
    (project / "first").rename(project.parent / "aside")
    (project / "second").write_text("2")
    pack(project, 3, full)
    (project / "first").write_text("again")
    run(project, full, project / "first", project / "second")
    assert [(row.label, row.preselected) for row in shown] == [("p/first", False), ("p/second", True)]


def test_indexed_file_missing_from_the_archive_is_not_listed(project, shown):
    paths = [project, project / "same"]
    index = build_index(project, [*paths, project / "edited"], None)
    archive = project.parent / "toolr-bak-20000101-000000.tar.zst"
    write_archive(project, paths, archive, index=index)
    run(project, archive, project)
    assert [row.label for row in shown] == ["p/same"]
    assert (project / "edited").exists()


def test_answering_no_deletes_nothing(project, shown):
    run(project, pack(project, 1), project, answer="n\n")
    assert (project / "same").exists()


def test_file_changed_while_listed_is_kept(project, monkeypatch):
    full = pack(project, 1)

    def edit_then_accept(rows):
        (project / "same").write_text("edited meanwhile")
        return set(range(len(rows)))

    monkeypatch.setattr(module, "pick", edit_then_accept)
    with pytest.raises(SystemExit):
        run(project, full, project)
    assert (project / "same").read_text() == "edited meanwhile"
    assert not (project / "edited").exists()


def test_links_are_deleted_but_not_followed(project, shown):
    outside = project.parent / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    os.symlink(outside, project / "link")
    run(project, pack(project, 1), project)
    assert not (project / "link").is_symlink()
    assert (outside / "keep").exists()


def test_path_outside_the_backup_is_refused(project, shown):
    with pytest.raises(SystemExit):
        run(project, pack(project, 1), project.parent)
    assert not shown


def test_checklist_keys():
    rows = [Row("a", 1, "x", True), Row("b", 1, "changed", False), Row("c", 1, "x", True)]
    checklist = Checklist(rows)
    checklist.press("up", 2)
    assert checklist.cursor == 0
    checklist.press("all", 2)
    assert checklist.ticked == set()
    checklist.press("all", 2)
    assert checklist.ticked == {0, 2}
    checklist.press("down", 2)
    checklist.press("toggle", 2)
    assert checklist.ticked == {0, 1, 2}
    checklist.press("page down", 2)
    assert checklist.cursor == 2
