"""Phase 5 tests for PII masking in the pipeline (gateway/pipeline.py step 5).

The sweep test is the main guarantee: every read tool, called on the seeded data by a
role that may not see PII, returns no raw Aadhaar, PAN, phone or email of any customer,
and the audit log holds none either. The rest pins down who sees what.
"""

import dataclasses
import json
import logging

import pytest

from demo_db.db import CUSTOMER_DB, connect_as_admin
from gateway.pipeline import ToolCallError

PII_COLUMNS = ["phone", "email", "pan", "aadhaar"]


@pytest.fixture
def gw(gateway, clean_gateway_db):
    return gateway


@pytest.fixture(scope="module")
def seeded_pii_values(seed_counts) -> set[str]:
    """Every raw PII value of every customer in the demo database."""
    with connect_as_admin(CUSTOMER_DB) as conn:
        rows = conn.execute("SELECT phone, email, pan, aadhaar FROM customers").fetchall()
    return {value for row in rows for value in row}


def every_read_call(gw) -> list[tuple[str, dict]]:
    """Each read tool once with its defaults and once by id, plus enough pages of
    demo_search_customers to return all 200 customers."""
    calls = []
    for tool in gw.registry.tools.values():
        if tool.write:
            continue
        if tool.binding["operation"] == "get_by_id":
            calls += [(tool.name, {"id": 1}), (tool.name, {"id": 2})]
        else:
            calls.append((tool.name, {}))
    calls += [
        ("demo_search_customers", {"limit": 50, "offset": offset}) for offset in range(0, 200, 50)
    ]
    return calls


def leaked(values: set[str], text: str) -> list[str]:
    return sorted(value for value in values if value in text)


@pytest.mark.parametrize("name", ["vera", "sam"])  # viewer, sales
def test_sweep_no_raw_pii_in_any_read_result_or_audit_row(
    gw, callers, name, seeded_pii_values, audit_rows
):
    returned_customers = set()
    for tool_name, arguments in every_read_call(gw):
        result = gw.pipeline.run_call(callers[name], tool_name, arguments)
        text = json.dumps(result, default=str)
        assert leaked(seeded_pii_values, text) == [], tool_name
        if tool_name.endswith("_customers") or tool_name == "demo_get_customers_by_id":
            returned_customers.update(row["id"] for row in result["rows"])

    assert len(returned_customers) == 200  # the sweep really saw every customer
    assert leaked(seeded_pii_values, json.dumps(audit_rows(), default=str)) == []


def test_masked_rows_keep_the_hint_and_the_other_columns(gw, callers, demo_db_value):
    row = gw.pipeline.run_call(callers["vera"], "demo_get_customers_by_id", {"id": 1})["rows"][0]
    raw_phone = demo_db_value("SELECT phone AS value FROM customers WHERE id = 1")
    assert row["phone"] == "+91XXXXXX" + raw_phone[-4:]
    assert row["aadhaar"].startswith("XXXX XXXX ")
    assert row["email"].endswith("***@example.com")
    assert row["pan"].startswith("XXXXXX")
    assert row["business_name"] == demo_db_value(
        "SELECT business_name AS value FROM customers WHERE id = 1"
    )


def test_admin_sees_unmasked_pii_because_the_policy_allows_it(gw, callers, demo_db_value):
    row = gw.pipeline.run_call(callers["ada"], "demo_get_customers_by_id", {"id": 1})["rows"][0]
    assert row["aadhaar"] == demo_db_value("SELECT aadhaar AS value FROM customers WHERE id = 1")


def test_admin_sees_masked_pii_when_the_policy_does_not_allow_it(gw, callers, seeded_pii_values):
    stricter = dataclasses.replace(gw.policy, unmasked_pii_roles=frozenset())
    pipeline = dataclasses.replace(gw.pipeline, policy=stricter)
    result = pipeline.run_call(callers["ada"], "demo_search_customers", {"limit": 50})
    assert leaked(seeded_pii_values, json.dumps(result, default=str)) == []


def test_admin_calls_are_still_masked_in_the_audit_log(gw, callers, audit_rows):
    note = "Kaveri Stores, call +919812345678"
    with pytest.raises(ToolCallError):
        gw.pipeline.run_call(
            callers["ada"], "demo_search_customers", {"business_name": note, "x": 1}
        )
    assert audit_rows()[0]["arguments"]["business_name"] == "Kaveri Stores, call +91XXXXXX5678"


def test_write_preview_returned_to_sales_is_masked_but_the_request_keeps_real_values(
    gw, callers, reseed_afterwards
):
    new_customer = {
        "business_name": "Kaveri Stores",
        "contact_name": "Ravi Kumar",
        "phone": "+919000000001",
        "email": "kaveri.stores@example.com",
        "pan": "ABCPK1234F",
        "aadhaar": "012345678906",
        "address_line": "12 Temple Road",
        "city": "Mandya",
        "pin_code": "571401",
        "customer_since": "2026-12-01",
    }
    result = gw.pipeline.run_call(callers["sam"], "demo_create_customers", new_customer)
    text = json.dumps(result, default=str)
    for column in PII_COLUMNS:
        assert new_customer[column] not in text, column
    assert "+91XXXXXX0001" in text
    stored = gw.approvals.get(result["approval_id"])["arguments"]
    assert {column: stored[column] for column in PII_COLUMNS} == {
        column: new_customer[column] for column in PII_COLUMNS
    }


def test_error_messages_are_masked(gw, callers):
    with pytest.raises(ToolCallError) as refused:
        gw.pipeline.run_call(callers["vera"], "demo_search_customers", {"city": 9812345678})
    assert "9812345678" not in str(refused.value)
    assert "XXXXXX5678" in str(refused.value)


def test_masking_time_is_logged(gw, callers, caplog):
    with caplog.at_level(logging.INFO, logger="gateway.pipeline"):
        gw.pipeline.run_call(callers["vera"], "demo_search_customers", {"limit": 5})
    assert any("pii masking for demo_search_customers took" in line for line in caplog.messages)
