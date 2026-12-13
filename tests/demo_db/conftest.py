"""Shared fixtures for the demo database tests. Used by pytest for tests/demo_db/.

These tests need Postgres running (`docker compose up -d`) and a filled-in .env.
"""

import psycopg
import pytest

from demo_db import seed as seed_module
from demo_db.db import connect_as_admin


@pytest.fixture(scope="session")
def seed_counts() -> dict:
    """Seed the database once for the whole test run; return the row counts."""
    try:
        return seed_module.seed()
    except psycopg.OperationalError as error:
        pytest.fail(f"Cannot reach Postgres. Is `docker compose up -d` running? ({error})")


@pytest.fixture
def admin_conn(seed_counts):
    """An admin connection to customer_demo after seeding; rolled back after each test."""
    with connect_as_admin() as conn:
        yield conn
        conn.rollback()
