"""Tests the least-privilege database roles (Phase 1, check 5; ADR 0002)."""

import psycopg
import pytest

from demo_db.db import GATEWAY_DB, connect_as_role

# Statements tb_reader must not be allowed to run. Each runs in its own transaction.
READER_FORBIDDEN = [
    "INSERT INTO products (sku, name, category, unit_price, stock_qty) "
    "VALUES ('X-1', 'x', 'x', 1, 1)",
    "UPDATE customers SET city = 'Mysuru' WHERE id = 1",
    "DELETE FROM order_items WHERE id = 1",
    "TRUNCATE invoices",
    "DROP TABLE customers",
    "CREATE TABLE sneaky (id int)",
]


@pytest.fixture
def reader_conn(seed_counts):
    with connect_as_role("tb_reader") as conn:
        yield conn
        conn.rollback()


@pytest.fixture
def writer_conn(seed_counts):
    with connect_as_role("tb_writer") as conn:
        yield conn
        conn.rollback()  # never keep a test write


def test_reader_connects_as_itself(reader_conn):
    assert reader_conn.execute("SELECT current_user").fetchone()[0] == "tb_reader"


def test_reader_can_select_every_table(reader_conn):
    for table in ["customers", "products", "orders", "order_items", "invoices"]:
        # Table names come from the fixed list above, not from input.
        count = reader_conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert count > 0


@pytest.mark.parametrize("statement", READER_FORBIDDEN)
def test_reader_cannot_write(reader_conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        reader_conn.execute(statement)


def test_reader_cannot_connect_to_gateway_database(seed_counts):
    with pytest.raises(psycopg.OperationalError, match="permission denied"):
        connect_as_role("tb_reader", dbname=GATEWAY_DB)


def test_writer_can_insert_and_update_orders(writer_conn):
    order_id = writer_conn.execute(
        "INSERT INTO orders (customer_id, order_date, status) "
        "VALUES (1, '2026-12-01', 'pending') RETURNING id"
    ).fetchone()[0]
    writer_conn.execute("UPDATE orders SET status = 'confirmed' WHERE id = %s", (order_id,))


def test_writer_can_update_customers(writer_conn):
    writer_conn.execute("UPDATE customers SET city = 'Hunsur' WHERE id = 1")


# The write tools only touch customers and orders (generator/config.yaml write_tables).
@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM orders WHERE id = 1",
        "DELETE FROM customers WHERE id = 1",
        "UPDATE products SET unit_price = 1 WHERE id = 1",
        "UPDATE invoices SET status = 'paid' WHERE id = 1",
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price, line_total) "
        "VALUES (1, 1, 1, 1, 1)",
    ],
)
def test_writer_cannot_delete_or_touch_tables_without_write_tools(writer_conn, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        writer_conn.execute(statement)
