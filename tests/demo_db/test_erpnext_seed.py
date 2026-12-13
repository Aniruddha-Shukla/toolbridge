"""Tests for demo_db/erpnext_seed.py: the fake ERPNext records, built without ERPNext."""

import re

from demo_db import erpnext_seed
from demo_db.seed import EMAIL_REGEX, PAN_REGEX, PHONE_REGEX

DATA = erpnext_seed.build_all("Commercial", "India", "Chamundi Wholesale Traders")


def test_same_records_on_every_run():
    assert erpnext_seed.build_all("Commercial", "India", "Chamundi Wholesale Traders") == DATA


def test_sizes():
    assert len(DATA["customers"]) == erpnext_seed.CUSTOMERS
    assert len(DATA["items"]) == erpnext_seed.ITEMS
    assert len(DATA["sales_orders"]) == erpnext_seed.SALES_ORDERS


def test_customer_names_are_unique_because_they_are_erpnext_ids():
    names = [customer["customer_name"] for customer in DATA["customers"]]
    assert len(set(names)) == len(names)


def test_personal_data_is_fake_and_well_formed():
    for customer in DATA["customers"]:
        assert re.match(PHONE_REGEX, customer["mobile_no"])
        assert re.match(EMAIL_REGEX, customer["email_id"])  # example.com only
        assert re.match(PAN_REGEX, customer["tax_id"])


def test_orders_use_known_customers_and_items_and_deliver_after_ordering():
    customers = {customer["customer_name"] for customer in DATA["customers"]}
    codes = {item["item_code"] for item in DATA["items"]}
    for order in DATA["sales_orders"]:
        assert order["customer"] in customers
        assert order["delivery_date"] >= order["transaction_date"]
        assert {line["item_code"] for line in order["items"]} <= codes


def test_every_item_group_is_created():
    assert {item["item_group"] for item in DATA["items"]} <= set(DATA["item_groups"])
