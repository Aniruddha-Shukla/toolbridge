"""Tests for generator/sql_introspect.py: type mapping, enum parsing, reading the live schema."""

import pytest
from sqlalchemy import types

from generator.sql_introspect import engine_from_env, json_type_for, parse_enum_check, read_tables


@pytest.mark.parametrize(
    ("sql_type", "expected"),
    [
        (types.Integer(), ("integer", None)),
        (types.BigInteger(), ("integer", None)),
        (types.Numeric(10, 2), ("number", None)),
        (types.Text(), ("string", None)),
        (types.String(20), ("string", None)),
        (types.Date(), ("string", "date")),
        (types.DateTime(), ("string", "date-time")),
        (types.Boolean(), ("boolean", None)),
    ],
)
def test_json_type_for(sql_type, expected):
    assert json_type_for(sql_type) == expected


def test_json_type_for_unknown_type_fails_loudly():
    with pytest.raises(ValueError, match="Unsupported"):
        json_type_for(types.LargeBinary())


def test_parse_enum_check_reads_postgres_any_array_form():
    sqltext = "status = ANY (ARRAY['unpaid'::text, 'paid'::text])"
    assert parse_enum_check(sqltext) == ("status", ("unpaid", "paid"))


def test_parse_enum_check_handles_outer_parentheses_and_quotes():
    sqltext = "((kind = ANY (ARRAY['shop''s'::text, 'b'::text])))"
    assert parse_enum_check(sqltext) == ("kind", ("shop's", "b"))


@pytest.mark.parametrize(
    "sqltext",
    ["unit_price > 0", "phone ~ '^\\+91[6-9][0-9]{9}$'::text", "due_date >= invoice_date"],
)
def test_parse_enum_check_ignores_other_checks(sqltext):
    assert parse_enum_check(sqltext) is None


@pytest.fixture(scope="module")
def live_tables(seed_counts):
    return {table.name: table for table in read_tables(engine_from_env("customer_demo"))}


def test_reads_all_five_demo_tables(live_tables):
    assert sorted(live_tables) == ["customers", "invoices", "order_items", "orders", "products"]


def test_reads_primary_keys_identity_and_indexes(live_tables):
    orders = live_tables["orders"]
    assert orders.primary_key == "id"
    assert orders.column("id").is_identity
    assert {"id", "customer_id"} <= orders.indexed_columns


def test_reads_status_enums_from_check_constraints(live_tables):
    assert live_tables["orders"].column("status").enum == (
        "pending",
        "confirmed",
        "shipped",
        "delivered",
        "cancelled",
    )
    assert live_tables["invoices"].column("status").enum == ("unpaid", "paid")


def test_reads_nullability_and_dates(live_tables):
    paid_on = live_tables["invoices"].column("paid_on")
    assert paid_on.nullable
    assert (paid_on.json_type, paid_on.json_format) == ("string", "date")
