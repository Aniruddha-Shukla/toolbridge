"""Phase 7 acceptance: one gateway serves demo_* and erpnext_* tools, and every guardrail
(policy, approvals, PII masking, audit) applies to ERPNext exactly as to Postgres.

Runs against the real local ERPNext, through the same Pipeline the MCP server uses. The
whole module is skipped unless ERPNext is up and `connectors.erpnext.setup` has written
the service keys into .env:

    docker compose --profile erpnext up -d
    uv run python -m connectors.erpnext.setup
"""

import dataclasses
import os
import uuid

import httpx
import pytest

from connectors.erpnext.setup import Admin
from gateway.approvals import ApprovalError
from gateway.pipeline import ToolCallError
from gateway.settings import erpnext_settings
from gateway.wiring import build_gateway


def erpnext_ready() -> str | None:
    """Why the tests cannot run, or None if they can."""
    url = os.environ.get("ERPNEXT_URL", "")
    key = os.environ.get("ERPNEXT_READER_API_KEY", "")
    if not url or not key or key.startswith("change-me"):
        return "ERPNext is not set up (run connectors.erpnext.setup)"
    try:
        httpx.get(f"{url}/api/method/ping", timeout=3, trust_env=False)
    except httpx.HTTPError:
        return f"ERPNext is not running at {url}"
    return None


@pytest.fixture(scope="module")
def both(seed_counts, gateway_db_ready, test_settings):
    """A gateway serving both systems, as with TOOLBRIDGE_SYSTEMS=demo,erpnext."""
    reason = erpnext_ready()
    if reason:
        pytest.skip(reason)
    settings = dataclasses.replace(
        test_settings, systems=["demo", "erpnext"], erpnext=erpnext_settings()
    )
    built = build_gateway(settings)
    built.check_systems()
    yield built
    built.close()


@pytest.fixture(scope="module")
def erpnext_admin():
    """ERPNext's Administrator, only to tidy up records the tests created."""
    return Admin(os.environ["ERPNEXT_URL"], os.environ["ERPNEXT_ADMIN_PASSWORD"])


def first_customer(both, caller) -> dict:
    result = both.pipeline.run_call(caller, "erpnext_list_customers", {"limit_page_length": 1})
    return result["rows"][0]


def test_one_gateway_serves_both_systems_with_prefixed_names(both, callers):
    names = {tool.name for tool in both.pipeline.visible_tools(callers["ada"])}
    assert {
        "demo_search_customers",
        "erpnext_list_customers",
        "erpnext_create_sales_order",
    } <= names
    assert all(name.startswith(("demo_", "erpnext_")) for name in names)


def test_viewers_never_see_erpnext_write_tools(both, callers):
    visible = both.pipeline.visible_tools(callers["vera"])
    assert any(tool.system == "erpnext" for tool in visible)
    assert not any(tool.write for tool in visible)


def test_service_accounts_are_the_gateways_own(both):
    assert both.readers["erpnext"].current_user() == "toolbridge-reader@example.com"
    assert both.writers["erpnext"].current_user() == "toolbridge-writer@example.com"


def test_reads_are_masked_for_viewers_and_raw_for_admins(both, callers):
    masked = first_customer(both, callers["vera"])
    raw = first_customer(both, callers["ada"])
    assert raw["mobile_no"].startswith("+91") and "X" not in raw["mobile_no"]
    assert (
        masked["mobile_no"].startswith("+91XXXXXX")
        and masked["mobile_no"][-4:] == raw["mobile_no"][-4:]
    )
    assert masked["email_id"] != raw["email_id"] and "***@example.com" in masked["email_id"]


def test_search_by_personal_data_is_refused_by_the_schema(both, callers):
    with pytest.raises(ToolCallError, match="Invalid arguments"):
        both.pipeline.run_call(
            callers["ada"], "erpnext_list_customers", {"filters": {"mobile_no": "+919000000001"}}
        )


def test_policy_is_default_deny_for_erpnext_too(both, callers, clean_gateway_db, audit_rows):
    customer = first_customer(both, callers["ada"])
    with pytest.raises(ToolCallError, match="may not call"):
        both.pipeline.run_call(
            callers["sam"],
            "erpnext_update_customer",
            {"name": customer["name"], "territory": "India"},
        )
    with pytest.raises(ToolCallError, match="may not call"):
        both.pipeline.run_call(callers["ivy"], "erpnext_list_items", {})
    denied = [row for row in audit_rows() if row["decision"] == "denied"]
    assert [row["tool"] for row in denied] == ["erpnext_update_customer", "erpnext_list_items"]


def test_a_write_waits_for_approval_then_runs_as_the_writer(
    both, callers, clean_gateway_db, audit_rows, erpnext_admin
):
    name = f"Test Shop {uuid.uuid4().hex[:8]}"
    arguments = {"customer_name": name, "mobile_no": "+919000000001", "tax_id": "ABCPK1234F"}
    pending = both.pipeline.run_call(callers["sam"], "erpnext_create_customer", arguments)
    try:
        assert pending["status"] == "pending_approval"
        assert pending["preview"]["operation"] == "POST"
        assert pending["preview"]["body"]["mobile_no"] == "+91XXXXXX0001"  # masked for sales
        assert not erpnext_admin.exists("Customer", name)  # nothing ran yet

        approval_id = pending["approval_id"]
        with pytest.raises(ApprovalError, match="may not approve"):
            both.approvals.approve(callers["sam"], approval_id)
        done = both.approvals.approve(callers["ada"], approval_id)
        assert done["status"] == "executed", done
        created = erpnext_admin.call("GET", f"/api/resource/Customer/{name}")
        assert created["owner"] == "toolbridge-writer@example.com"
    finally:
        if erpnext_admin.exists("Customer", name):
            erpnext_admin.call("DELETE", f"/api/resource/Customer/{name}")

    rows = audit_rows()
    assert [row["decision"] for row in rows] == ["pending_approval", "denied", "approved"]
    assert rows[0]["tool"] == "erpnext_create_customer"
    for row in rows:  # personal data never reaches the audit log
        assert "+919000000001" not in str(row) and "ABCPK1234F" not in str(row)
    assert rows[0]["arguments"]["mobile_no"] == "[REDACTED]"


def test_update_preview_shows_the_customer_as_it_is_now(both, callers, clean_gateway_db):
    customer = first_customer(both, callers["ada"])
    pending = both.pipeline.run_call(
        callers["ada"], "erpnext_update_customer", {"name": customer["name"], "territory": "India"}
    )
    assert pending["preview"]["rows_now"][0]["name"] == customer["name"]
    with pytest.raises(ApprovalError, match="your own request"):
        both.approvals.approve(callers["ada"], pending["approval_id"])
    assert both.approvals.reject(callers["abe"], pending["approval_id"])["status"] == "rejected"


def test_updating_a_missing_customer_is_refused_before_approval(both, callers, clean_gateway_db):
    with pytest.raises(ToolCallError, match="No record"):
        both.pipeline.run_call(
            callers["ada"],
            "erpnext_update_customer",
            {"name": "No Such Shop", "territory": "India"},
        )
