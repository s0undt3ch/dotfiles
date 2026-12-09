import os
import subprocess
from pathlib import Path

from tools.backup._selection import add_secrets, select


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
         "-c", "core.hooksPath=/dev/null", *args],
        cwd=cwd, check=True, capture_output=True,
    )


def names(root: Path, paths: list[Path]) -> set[str]:
    return {p.relative_to(root).as_posix() for p in paths}


def test_gitignore_respected(tmp_path):
    repo = tmp_path / "repo"
    write(repo / ".gitignore", "*.log\nbuild/\n.env\n")
    write(repo / "src/a.py")
    write(repo / "untracked.txt")
    write(repo / "noise.log")
    write(repo / "build/out.bin")
    git(repo, "init", "-q")
    got = names(tmp_path, select(tmp_path, home=tmp_path).paths)
    assert {"repo/src/a.py", "repo/untracked.txt", "repo/.git/HEAD"} <= got
    assert not {"repo/noise.log", "repo/build", "repo/build/out.bin"} & got


def test_root_inside_repo_still_uses_gitignore(tmp_path):
    write(tmp_path / ".gitignore", "*.log\n")
    write(tmp_path / "sub/a.log")
    write(tmp_path / "sub/a.txt")
    git(tmp_path, "init", "-q")
    got = names(tmp_path, select(tmp_path / "sub", home=tmp_path).paths)
    assert "sub/a.txt" in got and "sub/a.log" not in got


def test_build_dirs_kept_only_when_tracked_inside_git(tmp_path):
    repo = tmp_path / "repo"
    write(repo / "build/tracked.sh")
    git(repo, "init", "-q")
    git(repo, "add", "build/tracked.sh")
    write(repo / "dist/out.js")
    write(tmp_path / "plain/build/out.o")
    got = names(tmp_path, select(tmp_path, home=tmp_path).paths)
    assert "repo/build/tracked.sh" in got
    assert "repo/dist/out.js" not in got
    assert "plain/build/out.o" not in got


def test_secrets_held_back_even_when_ignored(tmp_path):
    repo = tmp_path / "repo"
    write(repo / ".gitignore", "*.pem\n")
    write(repo / "k.pem")
    write(repo / "tokenizer.py")
    git(repo, "init", "-q")
    git(repo, "add", "tokenizer.py")
    write(tmp_path / "credentials/prod")
    sel = select(tmp_path, home=tmp_path)
    assert names(tmp_path, sel.secrets) == {"repo/k.pem", "credentials"}
    assert "repo/tokenizer.py" in names(tmp_path, sel.paths)
    add_secrets(sel, home=tmp_path)
    assert {"repo/k.pem", "credentials/prod"} <= names(tmp_path, sel.paths)


def test_ignored_dirs_not_searched_for_secrets(tmp_path):
    write(tmp_path / ".gitignore", "venv/\n")
    write(tmp_path / "venv/lib/token.py")
    write(tmp_path / "venv/cacert.pem")
    git(tmp_path, "init", "-q")
    sel = select(tmp_path, home=tmp_path)
    assert not any("venv" in n for n in names(tmp_path, sel.paths + sel.secrets))


def test_tracked_files_override_skip_rules(tmp_path):
    write(tmp_path / ".env.example")
    write(tmp_path / "node_modules/patched.js")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-f", ".env.example", "node_modules/patched.js")
    write(tmp_path / ".env")
    write(tmp_path / "node_modules/other.js")
    got = names(tmp_path, select(tmp_path, home=tmp_path).paths)
    assert {".env.example", "node_modules/patched.js"} <= got
    assert not {".env", "node_modules/other.js"} & got


def test_worktree_skipped_only_when_main_repo_included(tmp_path):
    repo = tmp_path / "repo"
    write(repo / "a")
    git(repo, "init", "-q")
    git(repo, "add", "a")
    git(repo, "commit", "-qm", "a")
    git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    sel = select(tmp_path, home=tmp_path)
    assert names(tmp_path, sel.skipped_worktrees) == {"wt"}
    assert "wt/a" not in names(tmp_path, sel.paths)
    alone = select(tmp_path / "wt", home=tmp_path)
    assert tmp_path / "wt/a" in alone.paths


def test_exclude_and_old_archives(tmp_path):
    write(tmp_path / "Backups/old.tar.zst")
    write(tmp_path / "keep")
    got = names(tmp_path, select(tmp_path, home=tmp_path, exclude=[tmp_path / "Backups"]).paths)
    assert "keep" in got and not any(n.startswith("Backups") for n in got)


def test_symlink_not_followed(tmp_path):
    write(tmp_path / "outside/f")
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(tmp_path / "outside")
    got = names(root, select(root, home=tmp_path).paths)
    assert "link" in got and "link/f" not in got


def test_unreadable_dir_reported(tmp_path):
    locked = tmp_path / "locked"
    write(locked / "f")
    write(tmp_path / "ok")
    os.chmod(locked, 0)
    try:
        sel = select(tmp_path, home=tmp_path)
    finally:
        os.chmod(locked, 0o755)
    assert locked in sel.unreadable
    assert tmp_path / "ok" in sel.paths


def test_decomposed_unicode_names_survive_git(tmp_path):
    tracked = "tracked-ção.txt"
    untracked = "canção.txt"
    write(tmp_path / tracked)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    write(tmp_path / untracked)
    got = names(tmp_path, select(tmp_path, home=tmp_path).paths)
    assert {tracked, untracked} <= got


def test_unenterable_dir_does_not_abort(tmp_path):
    locked = tmp_path / "locked"
    write(locked / "f")
    write(tmp_path / "ok")
    os.chmod(locked, 0o644)
    try:
        sel = select(tmp_path, home=tmp_path)
    finally:
        os.chmod(locked, 0o755)
    assert locked in sel.unreadable
    assert tmp_path / "ok" in sel.paths


def test_vanishing_file_does_not_abort(tmp_path, monkeypatch):
    gone = write(tmp_path / "gone")
    write(tmp_path / "ok")
    real = Path.lstat

    def lstat(self):
        if self == gone:
            raise FileNotFoundError(self)
        return real(self)

    monkeypatch.setattr(Path, "lstat", lstat)
    sel = select(tmp_path, home=tmp_path)
    assert tmp_path / "ok" in sel.paths and gone not in sel.paths


def test_worktree_kept_when_its_main_repo_is_left_out(tmp_path):
    repo = tmp_path / "Desktop/repo"
    write(repo / "a")
    git(repo, "init", "-q")
    git(repo, "add", "a")
    git(repo, "commit", "-qm", "a")
    git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    write(tmp_path / "wt/uncommitted")
    sel = select(tmp_path, home=tmp_path)
    assert {"wt/a", "wt/uncommitted"} <= names(tmp_path, sel.paths)
    assert not sel.skipped_worktrees


def test_git_failure_is_reported(tmp_path):
    write(tmp_path / "repo/a")
    git(tmp_path / "repo", "init", "-q")
    (tmp_path / "repo/.git/index").write_bytes(b"broken")
    assert select(tmp_path, home=tmp_path).git_failed == [tmp_path / "repo"]


def test_secret_dir_with_a_tracked_file_still_asks_about_the_rest(tmp_path):
    write(tmp_path / "credentials/README")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", ".")
    write(tmp_path / "credentials/prod.json")
    sel = select(tmp_path, home=tmp_path)
    assert "credentials/README" in names(tmp_path, sel.paths)
    assert names(tmp_path, sel.secrets) == {"credentials/prod.json"}
