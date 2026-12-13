"""Fixtures for the demo database tests. Used by pytest for tests/demo_db/.

`seed_counts` (seed once per run) lives in tests/conftest.py so other folders share it.
"""

import pytest

from demo_db.db import connect_as_admin


@pytest.fixture
def admin_conn(seed_counts):
    """An admin connection to customer_demo after seeding; rolled back after each test."""
    with connect_as_admin() as conn:
        yield conn
        conn.rollback()
