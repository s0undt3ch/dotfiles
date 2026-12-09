import re
import subprocess

import pytest
from toolr.testing import make_context

from tools.backup.cli import bak


def listing(archive):
    return subprocess.run(["tar", "-tf", str(archive)], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "p").mkdir()
    (tmp_path / "p/a").write_text("x")
    (tmp_path / "p/k.pem").write_text("x")
    return tmp_path


def test_default_output_skips_secrets_without_tty(home, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    bak(make_context(home), home / "p")
    (archive,) = (home / "Backups").iterdir()
    assert re.fullmatch(r"toolr-bak-\d{8}-\d{6}\.tar\.(zst|gz)", archive.name)
    assert "p/a" in listing(archive) and "k.pem" not in listing(archive)


@pytest.mark.parametrize(("answer", "included"), [("y\n", True), ("n\n", False)])
def test_secret_prompt(home, monkeypatch, answer, included):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    out = home / "o.tar.zst"
    bak(make_context(home, prompt_input=answer), home / "p", output=out)
    assert ("k.pem" in listing(out)) is included


def test_dry_run_writes_nothing(home):
    ctx = make_context(home)
    bak(ctx, home / "p", dry_run=True)
    assert not (home / "Backups").exists()
    assert "k.pem" in ctx.stderr + ctx.stdout


def test_single_file(home):
    out = home / "o.tar.zst"
    bak(make_context(home), home / "p/a", output=out)
    assert listing(out).strip().endswith("a")


def test_missing_path_exits(home):
    with pytest.raises(SystemExit) as exc:
        bak(make_context(home), home / "nope")
    assert exc.value.code != 0


def test_symlinked_path_backs_up_what_it_points_to(home):
    (home / "link").symlink_to(home / "p")
    out = home / "o.tar.zst"
    bak(make_context(home), home / "link", output=out)
    assert "./p/a" in listing(out)
