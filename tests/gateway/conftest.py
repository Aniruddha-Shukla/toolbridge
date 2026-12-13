"""Fixtures for the gateway tests. Used by pytest for tests/gateway/.

They need Postgres running and a filled-in .env. Test users get fresh keys in a temporary
users file, so the tests never depend on (or reveal) the demo keys in config/users.yaml.
"""

import dataclasses

import pytest

from demo_db import seed as seed_module
from demo_db.db import CUSTOMER_DB, GATEWAY_DB, connect_as_admin, require_env
from gateway.auth import Caller, save_new_key
from gateway.db import make_engine, set_up
from gateway.pii.masking import PiiMasker
from gateway.settings import load_settings
from gateway.wiring import build_gateway

# Made-up test users: name -> role. Two admins, so one can approve the other's request.
TEST_USERS = {
    "vera": "viewer",
    "sam": "sales",
    "ada": "admin",
    "abe": "admin",
    "ivy": "intern",  # a role with no policy rules at all
}


@pytest.fixture(scope="session")
def callers() -> dict[str, Caller]:
    """{name: Caller} for the test users, e.g. callers["sam"] is the sales user."""
    return {name: Caller(name, role) for name, role in TEST_USERS.items()}


@pytest.fixture(scope="session")
def masker() -> PiiMasker:
    """The Presidio-based masker on its own (needs no database)."""
    return PiiMasker()


@pytest.fixture(scope="session")
def test_keys(tmp_path_factory) -> dict:
    """A users file with one fresh key per test user. Returns {"file": path, name: key}."""
    path = tmp_path_factory.mktemp("config") / "users.yaml"
    keys = {"file": path}
    for name, role in TEST_USERS.items():
        keys[name] = save_new_key(path, name, role)
    return keys


@pytest.fixture(scope="session")
def test_settings(test_keys):
    return dataclasses.replace(load_settings(), users_file=test_keys["file"])


@pytest.fixture(scope="session")
def gateway_db_ready(test_settings):
    """Create role tb_gateway and the gateway tables (idempotent), as the admin."""
    admin_engine = make_engine(
        test_settings.postgres_host,
        test_settings.postgres_port,
        require_env("POSTGRES_ADMIN_USER"),
        require_env("POSTGRES_ADMIN_PASSWORD"),
    )
    set_up(admin_engine, test_settings.gateway_db_password)
    admin_engine.dispose()


@pytest.fixture(scope="session")
def gateway(seed_counts, gateway_db_ready, test_settings):
    """The real gateway parts (registry, policy, connectors, audit, approvals, pipeline)."""
    built = build_gateway(test_settings)
    built.check_databases()
    yield built
    built.close()


@pytest.fixture
def clean_gateway_db(gateway_db_ready):
    """Empty audit_log and approvals before a test (as the admin: tb_gateway can't)."""
    with connect_as_admin(GATEWAY_DB) as conn:
        conn.execute("TRUNCATE audit_log, approvals RESTART IDENTITY")


@pytest.fixture(scope="module")
def reseed_afterwards(seed_counts):
    """For test modules that run approved writes: put the demo data back afterwards."""
    yield
    seed_module.seed()


def read_rows(dbname: str, query: str, params: tuple = ()) -> list[dict]:
    with connect_as_admin(dbname) as conn:
        cursor = conn.execute(query, params)
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


@pytest.fixture
def audit_rows():
    """A function returning every audit_log row, oldest first (read as the admin)."""
    return lambda: read_rows(GATEWAY_DB, "SELECT * FROM audit_log ORDER BY id")


@pytest.fixture
def demo_db_value():
    """A function returning one value from the demo database (read as the admin)."""
    return lambda query, params=(): read_rows(CUSTOMER_DB, query, params)[0]["value"]
