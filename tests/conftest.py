"""Fixtures shared by every test folder. Loaded automatically by pytest.

Tests that touch the database need Postgres running (`docker compose up -d`) and a
filled-in .env.
"""

import psycopg
import pytest

from demo_db import seed as seed_module


@pytest.fixture(scope="session")
def seed_counts() -> dict:
    """Seed the demo database once for the whole test run; return the row counts."""
    try:
        return seed_module.seed()
    except psycopg.OperationalError as error:
        pytest.fail(f"Cannot reach Postgres. Is `docker compose up -d` running? ({error})")
