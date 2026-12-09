"""Decide by name whether a path is backed up."""

from __future__ import annotations

from enum import Enum
from fnmatch import fnmatchcase
from pathlib import Path

HOME_SKIP = frozenset(
    """
    Library Applications Music Movies Desktop .Trash
    .mempalace .local/share/qdrant
    .ollama .android .rustup .pyenv .local/share/mise
    .cache .npm .cargo go .go .uv .bun
    .local/share/uv .local/share/aube .local/share/aquaproj-aqua
    .local/share/nvim .local/share/llmtrim .local/share/cursor-agent
    .java-caller .embedded-postgres-go
    .okta .kube .docker .snowflake .dbt .terraform.d .aws
    """.split()
)
JUNK_DIRS = frozenset(
    """node_modules target .venv .terraform __pycache__
    .mypy_cache .ruff_cache .pytest_cache""".split()
)
DROPPED = (".env*", ".npmrc*", ".pypirc", ".vault-token", ".emulator_console_auth_token")
BUILD_DIRS = frozenset({"build", "dist", "coverage"})
TRUSTED_DIRS = frozenset({".ssh", ".gnupg"})
SECRET_NAMES = (
    ".claude.json",
    "*_history",
    "*.history",
    "*.historynew",
    "history.sqlite",
    "*token*",
    "*secret*",
    "*credential*",
    "id_*",
    "auth.json",
    "hosts.yml",
    ".netrc",
)
SECRET_FILES = ("*.pem", "*.key")


class Verdict(Enum):
    KEEP = "keep"
    SKIP = "skip"
    SECRET = "secret"


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def classify(path: Path, *, home: Path, is_dir: bool) -> Verdict:
    """Classify one path from its name and position."""
    rel = path.relative_to(home) if path.is_relative_to(home) else None
    posix = rel.as_posix() if rel else ""
    name = path.name.lower()

    if is_dir and (posix in HOME_SKIP or path.name in JUNK_DIRS):
        return Verdict.SKIP
    if _matches(name, DROPPED):
        return Verdict.SKIP
    if TRUSTED_DIRS.intersection(path.parts):
        return Verdict.KEEP
    if name.endswith(".pub"):
        return Verdict.KEEP
    if posix == ".local/share/atuin" or posix.startswith(".local/share/atuin/"):
        return Verdict.SECRET
    if _matches(name, SECRET_NAMES):
        return Verdict.SECRET
    if not is_dir and _matches(name, SECRET_FILES):
        keynote = name.endswith(".key") and rel and rel.parts[0] in ("Documents", "Downloads")
        return Verdict.KEEP if keynote else Verdict.SECRET
    return Verdict.KEEP
