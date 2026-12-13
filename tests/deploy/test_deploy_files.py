"""Checks on the deployment files (Dockerfile, .dockerignore, render.yaml): no secrets in
the image or the Blueprint, and the service never gets the database admin's password."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET_VARS = {"TB_READER_PASSWORD", "TB_WRITER_PASSWORD", "TB_GATEWAY_PASSWORD"}


def blueprint_env() -> dict[str, dict]:
    blueprint = yaml.safe_load((REPO_ROOT / "render.yaml").read_text())
    (service,) = blueprint["services"]
    return {entry["key"]: entry for entry in service["envVars"]}


def test_passwords_have_no_value_in_the_blueprint():
    env = blueprint_env()
    for name in SECRET_VARS:
        assert env[name] == {"key": name, "sync": False}, name


def test_the_service_gets_no_admin_credentials():
    env = blueprint_env()
    assert not any(name.startswith("POSTGRES_ADMIN") for name in env)
    from_database = [
        entry["fromDatabase"]["property"] for entry in env.values() if "fromDatabase" in entry
    ]
    assert sorted(from_database) == ["host", "port"]  # never password or connectionString


def test_the_public_demo_serves_only_the_demo_system_with_users_from_a_secret_file():
    env = blueprint_env()
    assert env["TOOLBRIDGE_SYSTEMS"]["value"] == "demo"
    assert env["TOOLBRIDGE_USERS_FILE"]["value"] == "/etc/secrets/users.yaml"


def test_dockerignore_is_an_allow_list_that_keeps_secrets_out():
    lines = [
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert lines[0] == "*"  # ignore everything, then allow named paths
    allowed = {line[1:] for line in lines if line.startswith("!")}
    assert not any(
        path.startswith((".env", "config/users", "users", "tests", "evals")) for path in allowed
    )


def test_the_image_copies_no_users_file_and_runs_as_non_root():
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    copies = [line for line in dockerfile.splitlines() if line.startswith("COPY")]
    assert not any("users" in line or ".env" in line for line in copies)
    assert "USER toolbridge" in dockerfile
