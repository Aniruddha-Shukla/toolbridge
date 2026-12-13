"""Tests foreign keys, invoice totals and fake PII formats (Phase 1, check 4)."""

import random
import re

import psycopg
import pytest

from demo_db.seed import (
    AADHAAR_REGEX,
    EMAIL_REGEX,
    PAN_REGEX,
    PHONE_REGEX,
    make_aadhaar,
    make_email,
    make_pan,
    make_phone,
)
from gateway.pii import verhoeff

# (child table, child column, parent table). Every foreign key in schema.sql.
FOREIGN_KEYS = [
    ("orders", "customer_id", "customers"),
    ("order_items", "order_id", "orders"),
    ("order_items", "product_id", "products"),
    ("invoices", "order_id", "orders"),
]


@pytest.mark.parametrize(("child", "column", "parent"), FOREIGN_KEYS)
def test_every_foreign_key_resolves(admin_conn, child, column, parent):
    # Table and column names come from the fixed list above, never from input.
    query = psycopg.sql.SQL(
        "SELECT count(*) FROM {child} c LEFT JOIN {parent} p ON p.id = c.{column} "
        "WHERE p.id IS NULL"
    ).format(
        child=psycopg.sql.Identifier(child),
        parent=psycopg.sql.Identifier(parent),
        column=psycopg.sql.Identifier(column),
    )
    assert admin_conn.execute(query).fetchone()[0] == 0


def test_foreign_key_constraints_exist(admin_conn):
    """The schema must declare the foreign keys, not just happen to satisfy them."""
    rows = admin_conn.execute(
        """
        SELECT conrelid::regclass::text, a.attname, confrelid::regclass::text
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
        WHERE c.contype = 'f'
        """
    ).fetchall()
    assert sorted(rows) == sorted(FOREIGN_KEYS)


def test_every_invoice_total_equals_sum_of_its_items(admin_conn):
    mismatches = admin_conn.execute(
        """
        SELECT i.invoice_number, i.total_amount, sum(oi.line_total)
        FROM invoices i
        JOIN order_items oi ON oi.order_id = i.order_id
        GROUP BY i.id
        HAVING i.total_amount <> sum(oi.line_total)
        """
    ).fetchall()
    assert mismatches == []


def test_every_line_total_is_quantity_times_price(admin_conn):
    bad = admin_conn.execute(
        "SELECT count(*) FROM order_items WHERE line_total <> quantity * unit_price"
    ).fetchone()[0]
    assert bad == 0


def test_customer_pii_values_match_their_formats(admin_conn):
    customers = admin_conn.execute("SELECT id, phone, email, pan, aadhaar FROM customers")
    for customer_id, phone, email, pan, aadhaar in customers:
        assert re.fullmatch(PHONE_REGEX, phone), (customer_id, phone)
        assert re.fullmatch(EMAIL_REGEX, email), (customer_id, email)
        assert re.fullmatch(PAN_REGEX, pan), (customer_id, pan)
        assert re.fullmatch(AADHAAR_REGEX, aadhaar), (customer_id, aadhaar)
        assert verhoeff.is_valid(aadhaar), (customer_id, aadhaar)


def test_all_emails_use_example_com(admin_conn):
    not_example = admin_conn.execute(
        "SELECT count(*) FROM customers WHERE email NOT LIKE '%@example.com'"
    ).fetchone()[0]
    assert not_example == 0


def test_database_rejects_an_aadhaar_that_could_be_real(admin_conn):
    """Real Aadhaar numbers start with 2-9; the CHECK constraint must refuse them."""
    with pytest.raises(psycopg.errors.CheckViolation):
        admin_conn.execute("UPDATE customers SET aadhaar = %s WHERE id = 1", ("234567890123",))


def test_database_rejects_a_real_looking_email_domain(admin_conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        admin_conn.execute("UPDATE customers SET email = %s WHERE id = 1", ("a@gmail.com",))


# --- The generators themselves, without the database --------------------------------


def test_generators_always_match_their_formats():
    rng = random.Random(0)
    for _ in range(2000):
        assert re.fullmatch(PHONE_REGEX, make_phone(rng))
        assert re.fullmatch(PAN_REGEX, make_pan(rng, "Rao"))
        aadhaar = make_aadhaar(rng)
        assert re.fullmatch(AADHAAR_REGEX, aadhaar)
        assert verhoeff.is_valid(aadhaar), aadhaar


def test_fake_aadhaar_never_starts_with_an_issued_digit():
    rng = random.Random(0)
    first_digits = {make_aadhaar(rng)[0] for _ in range(2000)}
    assert first_digits == {"0", "1"}


def test_pan_uses_person_holder_type_and_surname_letter():
    pan = make_pan(random.Random(0), "Shetty")
    assert pan[3] == "P"
    assert pan[4] == "S"


def test_email_drops_characters_that_are_not_letters():
    assert make_email("Asha", "D’Alia", 7) == "asha.dalia7@example.com"
