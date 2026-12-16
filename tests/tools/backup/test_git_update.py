import os
import subprocess
from pathlib import Path

import pytest
from toolr.testing import make_context

from tools.backup.git_update import git_update


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)
    return result.stdout.strip()


def commit(repo: Path, name: str, content: str = "x") -> str:
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "commit", "-m", name)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    for key, value in {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def remote(tmp_path) -> Path:
    path = tmp_path / "remote"
    path.mkdir()
    git(path, "init", "-b", "main")
    commit(path, "first")
    return path


@pytest.fixture
def root(tmp_path) -> Path:
    path = tmp_path / "root"
    path.mkdir()
    return path


@pytest.fixture
def clone(remote, root) -> Path:
    path = root / "nested/deeper/clone"
    git(root, "clone", str(remote), str(path))
    return path


def update(root: Path):
    ctx = make_context(root)
    git_update(ctx, root)
    return ctx


def head(repo: Path, ref: str = "main") -> str:
    return git(repo, "rev-parse", ref)


def test_fast_forwards_checked_out_main(remote, root, clone):
    new = commit(remote, "second")
    git(remote, "tag", "v1")
    update(root)
    assert head(clone) == new
    assert (clone / "second").exists()
    assert git(clone, "tag") == "v1"


def test_a_moved_tag_does_not_block_the_update(remote, root, clone):
    git(remote, "tag", "nightly")
    update(root)
    old = head(clone, "nightly")
    new = commit(remote, "second")
    git(remote, "tag", "-f", "nightly")
    assert "tags not all fetched" in update(root).stderr
    assert head(clone) == new
    assert head(clone, "nightly") == old


def test_fast_forwards_main_that_is_not_checked_out(remote, root, clone):
    git(clone, "switch", "-c", "feature")
    new = commit(remote, "second")
    update(root)
    assert head(clone) == new
    assert git(clone, "branch", "--show-current") == "feature"
    assert not (clone / "second").exists()


def test_fast_forwards_around_unrelated_local_changes(remote, root, clone):
    (clone / "first").write_text("edited")
    new = commit(remote, "second")
    update(root)
    assert head(clone) == new
    assert (clone / "first").read_text() == "edited"


@pytest.mark.parametrize("name", ["first", "ignored"])
def test_keeps_local_files_the_update_would_overwrite(remote, root, clone, name):
    (clone / ".git/info/exclude").write_text("ignored\n")
    old = head(clone)
    (clone / name).write_text("mine")
    commit(remote, name, "theirs")
    update(root)
    assert head(clone) == old
    assert (clone / name).read_text() == "mine"
    assert head(clone, "origin/main") == head(remote)


def test_leaves_a_diverged_main_alone(remote, root, clone):
    mine = commit(clone, "mine")
    commit(remote, "theirs")
    update(root)
    assert head(clone) == mine
    assert head(clone, "origin/main") == head(remote)


def test_prefers_upstream(tmp_path, remote, root, clone):
    upstream = tmp_path / "upstream"
    git(tmp_path, "clone", str(remote), str(upstream))
    new = commit(upstream, "from-upstream")
    git(clone, "remote", "add", "upstream", str(upstream))
    update(root)
    assert head(clone) == new


def test_a_failing_repository_does_not_stop_the_others(remote, root, clone):
    broken = root / "aaa"
    git(root, "clone", str(remote), str(broken))
    git(broken, "remote", "set-url", "origin", str(root / "gone"))
    new = commit(remote, "second")
    with pytest.raises(SystemExit):
        update(root)
    assert head(clone) == new


def test_skips_a_repository_without_a_remote(root):
    git(root, "init", "-b", "main", "lonely")
    assert "no upstream or origin" in update(root).stderr


def test_worktrees_are_updated_once(remote, root, clone):
    git(clone, "worktree", "add", "-b", "feature", str(root / "worktree"))
    commit(remote, "second")
    assert update(root).stderr.count("fast-forwarded") == 1


@pytest.mark.parametrize("junk", ["node_modules", ".venv", "__pycache__", "venv"])
def test_does_not_look_inside_junk_directories(remote, root, junk):
    git(root, "clone", str(remote), str(root / "project" / junk / "clone"))
    assert not update(root).stderr
