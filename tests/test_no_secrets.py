"""Tests that no password or API key from .env is written in any project file.

Phase 1 check 6, extended in Phase 4 to the gateway's password and the demo API keys.

It scans every file except the ones .gitignore excludes (.env itself, .venv, caches),
so it also catches a secret in a file that is not yet committed.
"""

from pathlib import Path

import pytest
from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_VALUES = dotenv_values(PROJECT_ROOT / ".env")
# Every .env variable whose name says it holds a password or a key.
SECRET_VARS = sorted(name for name in ENV_VALUES if "PASSWORD" in name or "KEY" in name)
SKIPPED_DIRS = {".venv", ".git", "__pycache__", ".pytest_cache", ".ruff_cache"}
# The passwords the quick start needs. Optional features' keys (Gemini, ERPNext) may stay
# at their .env.example placeholder until you use them: a placeholder is not a secret.
REQUIRED_SECRETS = [
    "POSTGRES_ADMIN_PASSWORD",
    "TB_READER_PASSWORD",
    "TB_WRITER_PASSWORD",
    "TB_GATEWAY_PASSWORD",
]
PLACEHOLDER_PREFIX = "change-me"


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


def test_the_expected_secrets_are_checked():
    for name in REQUIRED_SECRETS:
        assert name in SECRET_VARS


@pytest.mark.parametrize("env_var", REQUIRED_SECRETS)
def test_required_passwords_are_not_placeholders(env_var):
    value = ENV_VALUES.get(env_var) or ""
    assert value, f"{env_var} is empty in .env"
    assert not value.startswith(PLACEHOLDER_PREFIX), f"{env_var} in .env is still the placeholder"


@pytest.mark.parametrize("env_var", SECRET_VARS)
def test_secret_does_not_appear_in_any_project_file(env_var):
    secret = ENV_VALUES[env_var]
    if not secret or secret.startswith(PLACEHOLDER_PREFIX):
        pytest.skip(f"{env_var} is not set up (placeholder): nothing secret to look for")
    for path in project_files():
        assert secret not in path.read_text(errors="ignore"), f"{env_var} found in {path}"
