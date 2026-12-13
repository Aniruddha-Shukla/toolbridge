"""Tests that the seed script is repeatable and hits the target sizes (Phase 1, checks 2-3)."""

import subprocess
import sys
from pathlib import Path

from psycopg import sql

from demo_db import seed as seed_module
from demo_db.db import connect_as_admin

TABLES = ["customers", "products", "orders", "order_items", "invoices"]
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def table_fingerprints() -> dict:
    """md5 of every row of every table, in id order: equal fingerprints mean equal data."""
    fingerprints = {}
    with connect_as_admin() as conn:
        for table in TABLES:
            query = sql.SQL("SELECT md5(string_agg(t::text, '|' ORDER BY t.id)) FROM {} t")
            fingerprints[table] = conn.execute(query.format(sql.Identifier(table))).fetchone()[0]
    return fingerprints


def test_target_sizes(seed_counts):
    assert seed_counts["customers"] == 200
    assert seed_counts["products"] == 100
    assert seed_counts["orders"] == 1000
    # 1 to 5 items per order, so "about 3,000".
    assert 2700 <= seed_counts["order_items"] <= 3300


def test_every_order_has_at_least_one_item(admin_conn):
    orders_without_items = admin_conn.execute(
        """
        SELECT count(*) FROM orders o
        WHERE NOT EXISTS (SELECT 1 FROM order_items oi WHERE oi.order_id = o.id)
        """
    ).fetchone()[0]
    assert orders_without_items == 0


def test_one_invoice_per_delivered_order(admin_conn):
    delivered_without_invoice = admin_conn.execute(
        """
        SELECT count(*) FROM orders o
        LEFT JOIN invoices i ON i.order_id = o.id
        WHERE o.status = 'delivered' AND i.id IS NULL
        """
    ).fetchone()[0]
    invoice_for_other_status = admin_conn.execute(
        """
        SELECT count(*) FROM invoices i
        JOIN orders o ON o.id = i.order_id
        WHERE o.status <> 'delivered'
        """
    ).fetchone()[0]
    assert delivered_without_invoice == 0
    assert invoice_for_other_status == 0


def test_seed_twice_gives_same_counts_and_same_data(seed_counts):
    first_fingerprints = table_fingerprints()

    second_counts = seed_module.seed()

    assert second_counts == seed_counts
    assert table_fingerprints() == first_fingerprints


def test_seed_runs_as_a_plain_script(seed_counts):
    """`python demo_db/seed.py` must work as well as `python -m demo_db.seed`."""
    result = subprocess.run(
        [sys.executable, "demo_db/seed.py"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "products        100" in result.stdout


def test_sizes_are_configurable():
    """Build rows without a database to check the sizes are honoured."""
    import random

    from faker import Faker

    fake = Faker("en_IN")
    fake.seed_instance(1)
    rng = random.Random(1)
    assert len(seed_module.build_customers(fake, rng, 7)) == 7
    assert len(seed_module.build_products(rng, 12)) == 12
