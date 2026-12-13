"""Resets the customer_demo database and fills it with fake data for the Mysuru distributor.

Run by a developer (`uv run python -m demo_db.seed`, or `uv run python demo_db/seed.py`)
and by tests/demo_db. Every run
first re-creates the schema from demo_db/schema.sql, then inserts data made by Faker
(en_IN) and a fixed random seed, so two runs give exactly the same rows.

All personal data is fake. Phone, PAN and Aadhaar values come from the small generators
below rather than from Faker, because Faker's formats vary and we need values that match
one regex each (see docs/decisions/0003-fake-pii-values.md).
"""

import argparse
import random
import re
import string
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
from faker import Faker
from psycopg import sql

# When run as a file (`python demo_db/seed.py`) instead of a module (`python -m
# demo_db.seed`), Python only puts demo_db/ on the import path, so `import demo_db`
# would fail. Adding the project root fixes that; with -m this changes nothing.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from demo_db.db import ROLE_PASSWORD_VARS, connect_as_admin, require_env  # noqa: E402
from gateway.pii import verhoeff  # noqa: E402 (must come after the path fix above)

SCHEMA_FILE = Path(__file__).parent / "schema.sql"

# Default sizes (BUILD_PLAN Phase 1, check 3). Order items come out at about 3 per order.
DEFAULT_CUSTOMERS = 200
DEFAULT_PRODUCTS = 100
DEFAULT_ORDERS = 1000
DEFAULT_RANDOM_SEED = 2026

# Orders fall in this fixed window. Using today's date instead would make every run
# produce different data.
FIRST_ORDER_DATE = date(2025, 12, 1)
LAST_ORDER_DATE = date(2026, 11, 30)

# Regexes for the fake PII values. The same patterns are CHECK constraints in schema.sql
# and are used by the tests.
PHONE_REGEX = r"^\+91[6-9][0-9]{9}$"
EMAIL_REGEX = r"^[a-z0-9.]+@example\.com$"
PAN_REGEX = r"^[A-Z]{5}[0-9]{4}[A-Z]$"
AADHAAR_REGEX = r"^[01][0-9]{11}$"

# Towns around Mysuru where the distributor's customers are, with a real postal PIN code
# for each town (public data, not personal data).
TOWNS = [
    ("Mysuru", "570001"),
    ("Mandya", "571401"),
    ("Nanjangud", "571301"),
    ("Hunsur", "571105"),
    ("Srirangapatna", "571438"),
    ("Chamarajanagar", "571313"),
    ("Kollegal", "571440"),
    ("T. Narasipura", "571124"),
    ("K.R. Nagar", "571602"),
    ("Hassan", "573201"),
]

SHOP_PREFIXES = ["Chamundi", "Kaveri", "Sri Lakshmi", "Mysore", "Sri Ganesh", "Nandi", "Kabini"]
SHOP_SUFFIXES = ["Traders", "Stores", "Provisions", "Agencies", "Enterprises", "Kirana Stores"]

# (name, category, price in rupees for the smallest pack). Generic goods, no brand names.
BASE_PRODUCTS = [
    ("Sona Masoori Rice", "Rice and grains", 65),
    ("Raw Rice", "Rice and grains", 48),
    ("Ragi", "Rice and grains", 52),
    ("Toor Dal", "Pulses", 150),
    ("Moong Dal", "Pulses", 130),
    ("Urad Dal", "Pulses", 140),
    ("Chana Dal", "Pulses", 95),
    ("Sugar", "Essentials", 46),
    ("Jaggery", "Essentials", 70),
    ("Iodised Salt", "Essentials", 25),
    ("Sunflower Oil", "Edible oils", 160),
    ("Groundnut Oil", "Edible oils", 210),
    ("Coconut Oil", "Edible oils", 260),
    ("Filter Coffee Powder", "Beverages", 240),
    ("Tea Dust", "Beverages", 180),
    ("Wheat Atta", "Flours", 50),
    ("Rava", "Flours", 55),
    ("Besan", "Flours", 90),
    ("Sambar Powder", "Spices", 120),
    ("Rasam Powder", "Spices", 110),
    ("Chilli Powder", "Spices", 200),
    ("Turmeric Powder", "Spices", 180),
    ("Tamarind", "Spices", 160),
    ("Poha", "Rice and grains", 60),
    ("Basmati Rice", "Rice and grains", 120),
    ("Masoor Dal", "Pulses", 110),
    ("Kabuli Chana", "Pulses", 120),
    ("Rajma", "Pulses", 140),
    ("Groundnuts", "Pulses", 130),
    ("Maida", "Flours", 45),
    ("Vermicelli", "Flours", 80),
    ("Mustard Seeds", "Spices", 110),
    ("Cumin Seeds", "Spices", 320),
    ("Coriander Powder", "Spices", 150),
    ("Cashews", "Dry fruits", 900),
    ("Raisins", "Dry fruits", 350),
]
# (label, how many smallest packs it equals). 37 base products x 3 packs = 111 possible.
PACK_SIZES = [("1 kg", 1), ("5 kg", 5), ("25 kg bag", 25)]

# How often each order status appears (weights, not percentages that must add to 100).
ORDER_STATUS_WEIGHTS = {
    "delivered": 60,
    "shipped": 12,
    "confirmed": 10,
    "pending": 10,
    "cancelled": 8,
}


@dataclass
class SeedSizes:
    customers: int = DEFAULT_CUSTOMERS
    products: int = DEFAULT_PRODUCTS
    orders: int = DEFAULT_ORDERS


# --- Small generators for fake PII values -------------------------------------------


def make_phone(rng: random.Random) -> str:
    """Fake Indian mobile number, e.g. +919812345678 (10 digits, first digit 6-9)."""
    first_digit = rng.choice("6789")
    rest = "".join(rng.choice(string.digits) for _ in range(9))
    return f"+91{first_digit}{rest}"


def make_pan(rng: random.Random, surname: str) -> str:
    """Fake PAN, e.g. ABCPS1234K.

    Real PAN layout: 3 letters, a holder-type letter (P = person), the first letter of
    the surname, 4 digits, a check letter. We copy the layout but pick the check letter
    at random, so the value only *looks* like a PAN.
    """
    series = "".join(rng.choice(string.ascii_uppercase) for _ in range(3))
    surname_letter = surname[0].upper() if surname[:1].isalpha() else "X"
    digits = "".join(rng.choice(string.digits) for _ in range(4))
    check_letter = rng.choice(string.ascii_uppercase)
    return f"{series}P{surname_letter}{digits}{check_letter}"


def make_aadhaar(rng: random.Random) -> str:
    """Fake Aadhaar number: 12 digits, starting with 0 or 1, ending in a Verhoeff check digit.

    UIDAI never issues Aadhaar numbers that start with 0 or 1, so these values can never
    belong to a real person (ADR 0003); schema.sql enforces that rule. The correct check
    digit makes them look real to a checksum-based recognizer, which Phase 5 relies on.
    """
    first_digit = rng.choice("01")
    middle = "".join(rng.choice(string.digits) for _ in range(10))
    eleven_digits = first_digit + middle
    return eleven_digits + verhoeff.check_digit(eleven_digits)


def make_email(first_name: str, last_name: str, customer_number: int) -> str:
    """Fake email on the reserved example.com domain, e.g. asha.rao17@example.com.

    The customer number keeps emails unique even when Faker repeats a name.
    """
    local_part = f"{first_name}.{last_name}".lower()
    local_part = re.sub(r"[^a-z.]", "", local_part)  # drop apostrophes, spaces, accents
    return f"{local_part}{customer_number}@example.com"


# --- Row builders: plain Python, no database ---------------------------------------


def random_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def build_customers(fake: Faker, rng: random.Random, count: int) -> list[dict]:
    customers = []
    used_pans: set[str] = set()
    used_aadhaars: set[str] = set()
    for number in range(1, count + 1):
        first_name = fake.first_name()
        last_name = fake.last_name()
        town, pin_code = rng.choice(TOWNS)

        # PAN and Aadhaar are UNIQUE in the schema; draw again on the (rare) repeat.
        pan = make_pan(rng, last_name)
        while pan in used_pans:
            pan = make_pan(rng, last_name)
        used_pans.add(pan)
        aadhaar = make_aadhaar(rng)
        while aadhaar in used_aadhaars:
            aadhaar = make_aadhaar(rng)
        used_aadhaars.add(aadhaar)

        customers.append(
            {
                "business_name": f"{rng.choice(SHOP_PREFIXES)} {rng.choice(SHOP_SUFFIXES)}",
                "contact_name": f"{first_name} {last_name}",
                "phone": make_phone(rng),
                "email": make_email(first_name, last_name, number),
                "pan": pan,
                "aadhaar": aadhaar,
                "address_line": fake.street_address().replace("\n", ", "),
                "city": town,
                "pin_code": pin_code,
                "customer_since": random_date(rng, date(2018, 1, 1), FIRST_ORDER_DATE),
            }
        )
    return customers


def build_products(rng: random.Random, count: int) -> list[dict]:
    combinations = [(base, pack) for pack in PACK_SIZES for base in BASE_PRODUCTS]
    if count > len(combinations):
        raise ValueError(f"At most {len(combinations)} products are available, not {count}.")

    products = []
    for number, ((name, category, base_price), (pack_label, pack_factor)) in enumerate(
        combinations[:count], start=1
    ):
        # Bigger packs are a little cheaper per kg; add +-10% noise so prices look real.
        price = base_price * pack_factor * (0.95 if pack_factor > 1 else 1.0)
        price *= rng.uniform(0.9, 1.1)
        products.append(
            {
                "sku": f"MYS-{number:03d}",
                "name": f"{name} {pack_label}",
                "category": category,
                "unit_price": Decimal(f"{price:.2f}"),
                "stock_qty": rng.randint(0, 500),
            }
        )
    return products


# --- Database steps ----------------------------------------------------------------


def reset_schema(conn: psycopg.Connection) -> None:
    """Drop and re-create all tables and grants by running schema.sql."""
    # psycopg runs a multi-statement script when no parameters are passed.
    conn.execute(SCHEMA_FILE.read_text())


def set_role_passwords(conn: psycopg.Connection) -> None:
    """Give tb_reader and tb_writer their passwords from .env.

    ALTER ROLE cannot take bound parameters, so the statement is composed with
    psycopg.sql, which quotes the role name and password safely. The values come from
    our own .env, never from a user.
    """
    for role, env_var in ROLE_PASSWORD_VARS.items():
        statement = sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(require_env(env_var))
        )
        conn.execute(statement)


def insert_customers(conn: psycopg.Connection, customers: list[dict]) -> list[int]:
    ids = []
    for row in customers:
        cur = conn.execute(
            """
            INSERT INTO customers (business_name, contact_name, phone, email, pan, aadhaar,
                                   address_line, city, pin_code, customer_since)
            VALUES (%(business_name)s, %(contact_name)s, %(phone)s, %(email)s, %(pan)s,
                    %(aadhaar)s, %(address_line)s, %(city)s, %(pin_code)s, %(customer_since)s)
            RETURNING id
            """,
            row,
        )
        ids.append(cur.fetchone()[0])
    return ids


def insert_products(conn: psycopg.Connection, products: list[dict]) -> dict[int, Decimal]:
    """Insert products; return {product id: unit price} for building order items."""
    prices = {}
    for row in products:
        cur = conn.execute(
            """
            INSERT INTO products (sku, name, category, unit_price, stock_qty)
            VALUES (%(sku)s, %(name)s, %(category)s, %(unit_price)s, %(stock_qty)s)
            RETURNING id
            """,
            row,
        )
        prices[cur.fetchone()[0]] = row["unit_price"]
    return prices


def insert_orders(
    conn: psycopg.Connection,
    rng: random.Random,
    order_count: int,
    customer_ids: list[int],
    product_prices: dict[int, Decimal],
) -> None:
    """Insert orders, their items, and one invoice for each delivered order."""
    statuses = list(ORDER_STATUS_WEIGHTS)
    weights = list(ORDER_STATUS_WEIGHTS.values())
    product_ids = list(product_prices)
    invoice_number = 0

    for _ in range(order_count):
        order_date = random_date(rng, FIRST_ORDER_DATE, LAST_ORDER_DATE)
        status = rng.choices(statuses, weights)[0]
        cur = conn.execute(
            "INSERT INTO orders (customer_id, order_date, status) VALUES (%s, %s, %s) RETURNING id",
            (rng.choice(customer_ids), order_date, status),
        )
        order_id = cur.fetchone()[0]

        # 1 to 5 different products per order: about 3 on average.
        items = []
        for product_id in rng.sample(product_ids, rng.randint(1, 5)):
            quantity = rng.randint(1, 40)
            unit_price = product_prices[product_id]
            items.append((order_id, product_id, quantity, unit_price, quantity * unit_price))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO order_items (order_id, product_id, quantity, unit_price, "
                "line_total) VALUES (%s, %s, %s, %s, %s)",
                items,
            )

        if status == "delivered":
            invoice_number += 1
            insert_invoice(conn, rng, order_id, order_date, invoice_number, items)


def insert_invoice(
    conn: psycopg.Connection,
    rng: random.Random,
    order_id: int,
    order_date: date,
    invoice_number: int,
    items: list[tuple],
) -> None:
    invoice_date = order_date + timedelta(days=rng.randint(1, 5))
    due_date = invoice_date + timedelta(days=30)
    total = sum(line_total for *_, line_total in items)
    if rng.random() < 0.7:
        status, paid_on = "paid", invoice_date + timedelta(days=rng.randint(0, 45))
    else:
        status, paid_on = "unpaid", None
    conn.execute(
        """
        INSERT INTO invoices (invoice_number, order_id, invoice_date, due_date,
                              total_amount, status, paid_on)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            f"INV-{invoice_date.year}-{invoice_number:05d}",
            order_id,
            invoice_date,
            due_date,
            total,
            status,
            paid_on,
        ),
    )


def seed(sizes: SeedSizes | None = None, random_seed: int = DEFAULT_RANDOM_SEED) -> dict:
    """Reset customer_demo and load fake data. Returns row counts per table."""
    sizes = sizes or SeedSizes()
    fake = Faker("en_IN")
    fake.seed_instance(random_seed)
    rng = random.Random(random_seed)

    customers = build_customers(fake, rng, sizes.customers)
    products = build_products(rng, sizes.products)

    # One transaction: if anything fails, the database is left as it was.
    with connect_as_admin() as conn:
        reset_schema(conn)
        set_role_passwords(conn)
        customer_ids = insert_customers(conn, customers)
        product_prices = insert_products(conn, products)
        insert_orders(conn, rng, sizes.orders, customer_ids, product_prices)
        return count_rows(conn)


def count_rows(conn: psycopg.Connection) -> dict:
    tables = ["customers", "products", "orders", "order_items", "invoices"]
    counts = {}
    for table in tables:
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        counts[table] = conn.execute(query).fetchone()[0]
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset customer_demo and load fake data.")
    parser.add_argument("--customers", type=int, default=DEFAULT_CUSTOMERS)
    parser.add_argument("--products", type=int, default=DEFAULT_PRODUCTS)
    parser.add_argument("--orders", type=int, default=DEFAULT_ORDERS)
    parser.add_argument("--seed", type=int, default=DEFAULT_RANDOM_SEED, help="random seed")
    args = parser.parse_args()

    counts = seed(SeedSizes(args.customers, args.products, args.orders), args.seed)
    for table, count in counts.items():
        print(f"{table:12} {count:6}")


if __name__ == "__main__":
    main()
