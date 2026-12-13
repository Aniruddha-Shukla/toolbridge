"""Phase 4 acceptance tests for the audit log (gateway/audit.py, gateway/db.py).

Every tool call and approval action writes exactly one audit_log row, including refused
and failed ones; arguments are stored redacted; the gateway's role cannot change or
delete audit rows; and a call that cannot be audited does not succeed.
"""

import psycopg
import pytest

from demo_db.db import GATEWAY_DB, connect
from gateway.approvals import ApprovalError
from gateway.audit import REDACTED, redact_arguments
from gateway.pipeline import ToolCallError


@pytest.fixture
def gw(gateway, clean_gateway_db, reseed_afterwards):
    return gateway


def call(gw, caller, tool, arguments):
    """Run a call and swallow the refusals/errors we provoke on purpose."""
    try:
        return gw.pipeline.run_call(caller, tool, arguments)
    except ToolCallError:
        return None


def test_every_kind_of_call_writes_exactly_one_row(gw, callers, audit_rows, monkeypatch):
    sam, ada, abe, vera = callers["sam"], callers["ada"], callers["abe"], callers["vera"]
    new_order = {"customer_id": 1, "order_date": "2026-12-12", "status": "pending"}

    call(gw, vera, "demo_search_products", {"limit": 2})  # 1 ok read
    call(gw, vera, "demo_create_orders", new_order)  # 2 denied by policy
    call(gw, vera, "drop_everything", {})  # 3 unknown tool
    call(gw, vera, "demo_get_orders_by_id", {"id": "x"})  # 4 invalid arguments
    first = call(gw, sam, "demo_create_orders", new_order)["approval_id"]  # 5 pending
    second = call(gw, sam, "demo_create_orders", new_order)["approval_id"]  # 6 pending
    gw.approvals.approve(ada, first)  # 7 approved and executed
    gw.approvals.reject(abe, second)  # 8 rejected
    with pytest.raises(ApprovalError):
        gw.approvals.approve(sam, second)  # 9 refused approval
    monkeypatch.setattr(gw.readers["demo"], "run_read", explode)
    with pytest.raises(RuntimeError):
        gw.pipeline.run_call(vera, "demo_search_products", {})  # 10 crash inside execution

    rows = audit_rows()
    assert len(rows) == 10
    outcomes = [(row["tool"], row["decision"], row["status"]) for row in rows]
    assert outcomes == [
        ("demo_search_products", "allowed", "ok"),
        ("demo_create_orders", "denied", "refused"),
        ("drop_everything", "denied", "refused"),
        ("demo_get_orders_by_id", "allowed", "error"),
        ("demo_create_orders", "pending_approval", "ok"),
        ("demo_create_orders", "pending_approval", "ok"),
        ("demo_create_orders", "approved", "ok"),
        ("demo_create_orders", "rejected", "ok"),
        ("demo_create_orders", "denied", "refused"),
        ("demo_search_products", "allowed", "error"),
    ]
    assert [row["user_name"] for row in rows] == [
        "vera", "vera", "vera", "vera", "sam", "sam", "ada", "abe", "sam", "vera"
    ]  # fmt: skip
    assert rows[4]["approval_id"] == first and rows[6]["approval_id"] == first
    assert "RuntimeError: database on fire" in rows[9]["error"]
    assert all(row["latency_ms"] >= 0 and row["occurred_at"] for row in rows)


def explode(*args, **kwargs):
    raise RuntimeError("database on fire")


def test_arguments_are_redacted_in_the_audit_log(gw, callers, audit_rows):
    new_customer = {
        "business_name": "Call +919812345678 Traders",
        "contact_name": "Ravi Kumar",
        "phone": "+919000000001",
        "email": "ravi@example.com",
        "pan": "ABCPK1234F",
        "aadhaar": "012345678901",
        "address_line": "12 Temple Road",
        "city": "Mandya",
        "pin_code": "571401",
        "customer_since": "2026-12-01",
    }
    result = gw.pipeline.run_call(callers["sam"], "demo_create_customers", new_customer)

    stored = audit_rows()[0]["arguments"]
    for name in ["phone", "email", "pan", "aadhaar"]:
        assert stored[name] == REDACTED
    assert stored["business_name"] == "Call +91XXXXXX5678 Traders"  # PII inside free text
    assert stored["city"] == "Mandya"  # not PII, kept for the audit trail
    # The approval keeps the real values: the approved write needs them.
    assert gw.approvals.get(result["approval_id"])["arguments"]["aadhaar"] == "012345678901"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("aadhaar 0123 4567 8906 here", "aadhaar XXXX XXXX 8906 here"),
        ("pan abcpk1234f", "pan XXXXXX234f"),
        ("mail a.b@example.com now", "mail a***@example.com now"),
        ("call 9876543210", "call XXXXXX3210"),
        ("call +91 9876543210 or +91-9876543210", "call +91XXXXXX3210 or +91XXXXXX3210"),
        ("order 345 for Mandya", "order 345 for Mandya"),
    ],
)
def test_pii_in_free_text_arguments_is_masked(masker, text, expected):
    assert redact_arguments({"note": text}, masker) == {"note": expected}


def test_pii_argument_names_are_hidden_even_when_malformed(masker):
    """A mistyped phone number is not found by the masker, but it is still a phone number."""
    assert redact_arguments({"phone": "98765"}, masker) == {"phone": REDACTED}


def test_numbers_and_missing_arguments_are_kept(masker):
    assert redact_arguments({"id": 7, "limit": 5}, masker) == {"id": 7, "limit": 5}
    assert redact_arguments(None, masker) is None


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET decision = 'allowed'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "DROP TABLE audit_log",
        "DELETE FROM approvals",
    ],
)
def test_gateway_role_cannot_rewrite_history(gw, statement):
    """tb_gateway may insert audit rows but never change or delete them."""
    with connect("tb_gateway", gw.settings.gateway_db_password, GATEWAY_DB) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


def test_a_call_that_cannot_be_audited_fails(gw, callers, monkeypatch):
    """Fail closed: if the audit row can't be written, the caller gets an error, not data."""

    def broken_write(record):
        raise RuntimeError("audit database unreachable")

    monkeypatch.setattr(gw.audit, "write", broken_write)
    with pytest.raises(RuntimeError, match="audit database unreachable"):
        gw.pipeline.run_call(callers["vera"], "demo_search_products", {"limit": 1})
