from pathlib import Path

import pytest

from tools.backup._rules import Verdict, classify

HOME = Path("/home/u")


def check(rel: str, is_dir: bool = False) -> Verdict:
    return classify(HOME / rel, home=HOME, is_dir=is_dir)


@pytest.mark.parametrize(
    "rel",
    [
        "Library", "Applications", "Music", "Movies", "Desktop", ".Trash",
        ".ollama", ".android", ".rustup", ".pyenv", ".local/share/mise",
        ".cache", ".npm", ".cargo", "go", ".go", ".uv", ".bun",
        ".local/share/uv", ".local/share/aube", ".local/share/aquaproj-aqua",
        ".local/share/nvim", ".local/share/llmtrim", ".local/share/cursor-agent",
        ".java-caller", ".embedded-postgres-go",
        ".okta", ".kube", ".docker", ".snowflake", ".dbt", ".terraform.d", ".aws",
    ],
)
def test_home_dirs_skipped(rel):
    assert check(rel, is_dir=True) is Verdict.SKIP


def test_deja_index_is_kept():
    # The only copy of sessions Claude Code has already deleted.
    assert check(".local/share/deja/index.db", is_dir=True) is Verdict.KEEP


def test_keynote_decks_are_kept():
    assert check("Documents/talk.key", is_dir=True) is Verdict.KEEP
    assert check("Documents/talk.key") is Verdict.KEEP
    assert check("Downloads/a/talk.key") is Verdict.KEEP
    assert check("projects/x/server.key") is Verdict.SECRET


def test_home_rules_do_not_apply_deeper():
    assert check("projects/x/go", is_dir=True) is Verdict.KEEP
    assert check("projects/x/Library", is_dir=True) is Verdict.KEEP


@pytest.mark.parametrize(
    "name",
    ["node_modules", "target", ".venv", ".terraform", "__pycache__",
     ".mypy_cache", ".ruff_cache", ".pytest_cache"],
)
def test_junk_dirs_skipped_anywhere(name):
    assert check(f"projects/x/{name}", is_dir=True) is Verdict.SKIP


@pytest.mark.parametrize(
    "rel",
    [".env", "p/.env.local", "p/.envrc", ".npmrc", ".npmrc.dmg-1.bak", ".pypirc",
     ".vault-token", ".emulator_console_auth_token"],
)
def test_dropped_files(rel):
    assert check(rel) is Verdict.SKIP


@pytest.mark.parametrize(
    "rel",
    [".claude.json", "credentials", ".zsh_history", ".bash_history", ".python_history",
     ".sqlite_history", ".local/share/atuin/history.db", "p/api-token.txt",
     "p/My_Secret.yml", "p/credentials.json", "p/cert.pem", "p/server.key",
     "p/id_ed25519", "p/auth.json", ".config/gh/hosts.yml", ".netrc"],
)
def test_secrets(rel):
    assert check(rel) is Verdict.SECRET


@pytest.mark.parametrize(
    "rel",
    [".ssh/id_ed25519", ".ssh/server.key", ".gnupg/private-keys-v1.d/a.key",
     "p/id_ed25519.pub", ".claude/settings.json", ".claude.bak-2026-11-03/x",
     ".config/fish/config.fish", "Documents/a.pdf"],
)
def test_kept(rel):
    assert check(rel) is Verdict.KEEP


@pytest.mark.parametrize(
    "rel",
    [".zsh_sessions/A1.history", ".zsh_sessions/A1.historynew", ".ipython/profile_default/history.sqlite"],
)
def test_other_history_files_are_secrets(rel):
    assert check(rel) is Verdict.SECRET


def test_aws_is_dropped_wherever_it_is():
    assert check("projects/x/.aws", is_dir=True) is Verdict.SKIP
