"""Fake data for the ERPNext customer system (Phase 7): item groups, items, customers and
sales orders for the same made-up Mysuru distributor as the demo database.

Called by connectors/erpnext/setup.py, which sends these records to ERPNext through its
REST API as the Administrator. The builders below are plain Python (no network), so they
are unit-tested in tests/demo_db/test_erpnext_seed.py. Values reuse the demo seed's
generators: phone numbers, PAN-like tax IDs and example.com emails are all fake.
"""

import random
from datetime import date, timedelta

from faker import Faker

from demo_db.seed import (
    BASE_PRODUCTS,
    SHOP_PREFIXES,
    SHOP_SUFFIXES,
    TOWNS,
    make_email,
    make_pan,
    make_phone,
)

RANDOM_SEED = 2026
CUSTOMERS = 25
SALES_ORDERS = 20
FIRST_ORDER_DATE = date(2026, 11, 1)
LAST_ORDER_DATE = date(2026, 12, 10)
# The first ITEMS products of BASE_PRODUCTS become ERPNext items, sold per kg.
ITEMS = 20


def item_code(name: str) -> str:
    """'Toor Dal' -> 'TOOR-DAL-1KG'."""
    return "-".join(name.upper().split()) + "-1KG"


def build_item_groups() -> list[str]:
    return sorted({category.capitalize() for _, category, _ in BASE_PRODUCTS[:ITEMS]})


def build_items() -> list[dict]:
    """Non-stock items (no warehouse needed), priced in the Standard Selling price list."""
    return [
        {
            "item_code": item_code(name),
            "item_name": f"{name} 1 kg",
            "item_group": category.capitalize(),
            "stock_uom": "Kg",
            "is_stock_item": 0,
            "standard_rate": price,
        }
        for name, category, price in BASE_PRODUCTS[:ITEMS]
    ]


def build_customers(
    rng: random.Random, fake: Faker, customer_group: str, territory: str
) -> list[dict]:
    """Customers with a unique name (the ERPNext ID), e.g. 'Kaveri Stores, Hunsur'."""
    customers = []
    used_names: set[str] = set()
    number = 0
    while len(customers) < CUSTOMERS:
        number += 1
        town, _ = rng.choice(TOWNS)
        name = f"{rng.choice(SHOP_PREFIXES)} {rng.choice(SHOP_SUFFIXES)}, {town}"
        first_name, last_name = fake.first_name(), fake.last_name()
        if name in used_names:
            continue
        used_names.add(name)
        customers.append(
            {
                "customer_name": name,
                "customer_type": "Company",
                "customer_group": customer_group,
                "territory": territory,
                "mobile_no": make_phone(rng),
                "email_id": make_email(first_name, last_name, number),
                "tax_id": make_pan(rng, last_name),
            }
        )
    return customers


def build_sales_orders(rng: random.Random, customer_names: list[str], company: str) -> list[dict]:
    """Orders over the last weeks, one to three items each. `submit` marks the ones to
    submit, so the list shows both Draft and To Deliver and Bill orders."""
    codes = [item_code(name) for name, _, _ in BASE_PRODUCTS[:ITEMS]]
    orders = []
    for _ in range(SALES_ORDERS):
        ordered_on = FIRST_ORDER_DATE + timedelta(
            days=rng.randint(0, (LAST_ORDER_DATE - FIRST_ORDER_DATE).days)
        )
        deliver_on = ordered_on + timedelta(days=rng.randint(2, 10))
        orders.append(
            {
                "customer": rng.choice(customer_names),
                "company": company,
                "transaction_date": ordered_on.isoformat(),
                "delivery_date": deliver_on.isoformat(),
                "items": [
                    {"item_code": code, "qty": rng.choice([5, 10, 25, 50])}
                    for code in rng.sample(codes, rng.randint(1, 3))
                ],
                "submit": rng.random() < 0.6,
            }
        )
    return orders


def build_all(customer_group: str, territory: str, company: str) -> dict:
    """Every record, the same on every run (fixed random seed)."""
    rng = random.Random(RANDOM_SEED)
    fake = Faker("en_IN")
    fake.seed_instance(RANDOM_SEED)
    customers = build_customers(rng, fake, customer_group, territory)
    names = [customer["customer_name"] for customer in customers]
    return {
        "item_groups": build_item_groups(),
        "items": build_items(),
        "customers": customers,
        "sales_orders": build_sales_orders(rng, names, company),
    }
