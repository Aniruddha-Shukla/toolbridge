"""Tests that no password from .env is written in any project file (Phase 1, check 6).

It scans every file except the ones .gitignore excludes (.env itself, .venv, caches),
so it also catches a secret in a file that is not yet committed.
"""

from pathlib import Path

import pytest

from demo_db.db import require_env

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SECRET_VARS = ["POSTGRES_ADMIN_PASSWORD", "TB_READER_PASSWORD", "TB_WRITER_PASSWORD"]
SKIPPED_DIRS = {".venv", ".git", "__pycache__", ".pytest_cache", ".ruff_cache"}


def project_files() -> list[Path]:
    files = []
    for path in PROJECT_ROOT.rglob("*"):
        if any(part in SKIPPED_DIRS for part in path.relative_to(PROJECT_ROOT).parts):
            continue
        if path.is_file() and path.name != ".env":
            files.append(path)
    return files


def test_env_file_is_git_ignored():
    ignored = (PROJECT_ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in ignored


@pytest.mark.parametrize("env_var", SECRET_VARS)
def test_password_does_not_appear_in_any_project_file(env_var):
    secret = require_env(env_var)
    assert not secret.startswith("change-me"), f"{env_var} in .env is still the placeholder"
    for path in project_files():
        assert secret not in path.read_text(errors="ignore"), f"{env_var} found in {path}"
