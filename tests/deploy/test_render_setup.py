"""Tests for deploy/render_setup.py's safety checks. The full run was rehearsed against a
fresh Postgres with a non-superuser admin (BUILD_LOG, Phase 8); these need no database."""

import os

import pytest

from deploy.render_setup import (
    REQUIRED_VARS,
    SetupError,
    check_env_file,
    check_role_passwords,
    require_tls_for_remote_hosts,
)

STRONG = "x" * 24


def write_env(path, values: dict) -> None:
    path.write_text("".join(f"{name}={value}\n" for name, value in values.items()))


def test_every_value_must_be_in_the_env_file_itself(tmp_path):
    env_file = tmp_path / ".env.render"
    complete = {name: "something" for name in REQUIRED_VARS}
    write_env(env_file, complete)
    check_env_file(env_file)

    # The local .env would otherwise fill the gap with a local password.
    write_env(env_file, {k: v for k, v in complete.items() if k != "TB_GATEWAY_PASSWORD"})
    with pytest.raises(SetupError, match="missing: TB_GATEWAY_PASSWORD"):
        check_env_file(env_file)


def test_remote_hosts_must_use_tls(monkeypatch):
    monkeypatch.setenv("PGSSLMODE", "disable")  # an env file cannot turn TLS off
    assert require_tls_for_remote_hosts("dpg-abc123-a.singapore-postgres.render.com") == "require"
    assert os.environ["PGSSLMODE"] == "require"
    assert require_tls_for_remote_hosts("127.0.0.1") == "prefer"


@pytest.mark.parametrize("weak", ["change-me-reader", "short"])
def test_placeholder_or_short_role_passwords_are_refused(monkeypatch, weak):
    monkeypatch.setenv("TB_READER_PASSWORD", weak)
    monkeypatch.setenv("TB_WRITER_PASSWORD", STRONG)
    monkeypatch.setenv("TB_GATEWAY_PASSWORD", STRONG)
    with pytest.raises(SetupError, match="TB_READER_PASSWORD"):
        check_role_passwords()


def test_strong_role_passwords_pass(monkeypatch):
    for name in ["TB_READER_PASSWORD", "TB_WRITER_PASSWORD", "TB_GATEWAY_PASSWORD"]:
        monkeypatch.setenv(name, STRONG)
    check_role_passwords()
