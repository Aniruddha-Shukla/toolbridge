"""Tests for the admin UI (gateway/admin): sign-in by role, approving a write end to end,
CSRF, the audit log viewer and the security headers. Uses the real app (TestClient), the
test users from conftest.py and the demo database.
"""

import re

import pytest
from fastapi.testclient import TestClient

from gateway.main import create_app
from gateway.wiring import build_gateway

CSRF = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture(scope="module")
def running_app(seed_counts, gateway_db_ready, test_settings):
    """The app, started once for this file (its MCP session manager can start only once)."""
    with TestClient(create_app(test_settings), follow_redirects=False) as test_client:
        yield test_client


@pytest.fixture
def client(running_app, clean_gateway_db):
    """The running app with no session cookie, and empty audit/approval tables."""
    running_app.cookies.clear()
    return running_app


@pytest.fixture(scope="module")
def requester(test_settings):
    """A second gateway on the same databases, used to make pending requests."""
    built = build_gateway(test_settings)
    built.check_systems()
    yield built.pipeline
    built.close()


def sign_in(client, key: str):
    return client.post("/admin/login", data={"api_key": key})


def csrf_token(client) -> str:
    return CSRF.search(client.get("/admin/approvals").text).group(1)


def test_pages_need_a_session(client):
    for path in ["/admin/approvals", "/admin/audit", "/admin/tools", "/admin/policy"]:
        response = client.get(path)
        assert response.status_code == 303 and response.headers["location"] == "/admin/login"


def test_non_approvers_get_403_and_unknown_keys_401_and_both_are_audited(
    client, test_keys, audit_rows
):
    assert sign_in(client, test_keys["vera"]).status_code == 403
    assert sign_in(client, test_keys["sam"]).status_code == 403
    assert sign_in(client, "tb_not_a_real_key").status_code == 401
    assert "toolbridge_admin" not in client.cookies
    rows = audit_rows()
    assert [(row["user_name"], row["decision"]) for row in rows] == [
        ("vera", "denied"),
        ("sam", "denied"),
        (None, "unauthenticated"),
    ]
    assert "tb_not_a_real_key" not in str(rows)


def test_an_approver_signs_in_with_a_strict_http_only_cookie(client, test_keys):
    response = sign_in(client, test_keys["ada"])
    assert response.status_code == 303 and response.headers["location"] == "/admin/approvals"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/admin" in cookie
    assert test_keys["ada"] not in response.headers["set-cookie"]
    for path in ["/admin/approvals", "/admin/audit", "/admin/tools", "/admin/policy"]:
        assert client.get(path).status_code == 200, path


def test_a_manager_approves_a_pending_write_end_to_end(
    client, test_keys, callers, requester, demo_db_value, reseed_afterwards
):
    pending = requester.run_call(
        callers["sam"], "demo_update_orders", {"id": 3, "status": "cancelled"}
    )
    approval_id = pending["approval_id"]
    sign_in(client, test_keys["ada"])
    page = client.get("/admin/approvals").text
    assert f"#{approval_id}" in page and "demo_update_orders" in page

    response = client.post(
        f"/admin/approvals/{approval_id}/approve",
        data={"csrf_token": csrf_token(client)},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert f"Request {approval_id}: executed" in response.text
    assert "<html" not in response.text  # HTMX gets only the replacement card
    assert demo_db_value("SELECT status AS value FROM orders WHERE id = 3") == "cancelled"
    assert f"#{approval_id}" not in client.get("/admin/approvals").text


def test_without_the_csrf_token_nothing_is_approved(client, test_keys, callers, requester):
    pending = requester.run_call(
        callers["sam"], "demo_update_orders", {"id": 4, "status": "shipped"}
    )
    sign_in(client, test_keys["ada"])
    for data in ({}, {"csrf_token": "guessed"}):
        response = client.post(f"/admin/approvals/{pending['approval_id']}/approve", data=data)
        assert response.status_code == 403
    assert f"#{pending['approval_id']}" in client.get("/admin/approvals").text


def test_an_approver_cannot_approve_their_own_request(client, test_keys, callers, requester):
    pending = requester.run_call(
        callers["ada"], "demo_update_orders", {"id": 5, "status": "shipped"}
    )
    sign_in(client, test_keys["ada"])
    response = client.post(
        f"/admin/approvals/{pending['approval_id']}/approve",
        data={"csrf_token": csrf_token(client)},
    )
    assert "your own request" in response.text
    assert f"#{pending['approval_id']}" in client.get("/admin/approvals").text


def test_rejecting_from_the_ui(client, test_keys, callers, requester):
    pending = requester.run_call(
        callers["sam"], "demo_update_orders", {"id": 6, "status": "shipped"}
    )
    sign_in(client, test_keys["abe"])
    response = client.post(
        f"/admin/approvals/{pending['approval_id']}/reject", data={"csrf_token": csrf_token(client)}
    )
    assert f"Request {pending['approval_id']}: rejected" in response.text


def test_audit_log_filters_use_bound_values(client, test_keys, callers, requester):
    requester.run_call(callers["vera"], "demo_search_products", {"limit": 1})
    sign_in(client, test_keys["ada"])
    filtered = client.get("/admin/audit", params={"tool": "demo_search_products"}).text
    assert "demo_search_products" in filtered
    injected = client.get("/admin/audit", params={"tool": "x' OR '1'='1"}).text
    assert "No matching rows." in injected


def test_admin_pages_send_security_headers(client, test_keys):
    sign_in(client, test_keys["ada"])
    headers = client.get("/admin/approvals").headers
    assert "script-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
    assert client.get("/admin/static/htmx-2.0.11.min.js").status_code == 200


def test_signing_out_ends_the_session(client, test_keys):
    sign_in(client, test_keys["ada"])
    token = csrf_token(client)
    client.post("/admin/logout", data={"csrf_token": token})
    assert client.get("/admin/approvals").status_code == 303


def test_personal_data_in_previews_follows_the_masking_policy(
    client, test_keys, callers, requester
):
    pending = requester.run_call(
        callers["sam"],
        "demo_create_customers",
        {
            "business_name": "Kaveri Stores",
            "contact_name": "Test Person",
            "phone": "+919000000001",
            "email": "test.person@example.com",
            "pan": "ABCPK1234F",
            "aadhaar": "012345678901",
            "address_line": "1 Main Road",
            "city": "Mandya",
            "pin_code": "571401",
            "customer_since": "2026-12-01",
        },
    )
    sign_in(client, test_keys["ada"])  # admin is in unmasked_pii_roles
    assert "+919000000001" in client.get("/admin/approvals").text
    client.post(
        f"/admin/approvals/{pending['approval_id']}/reject", data={"csrf_token": csrf_token(client)}
    )


def test_the_browser_favicon_request_is_answered_and_not_audited(client, audit_rows):
    # Browsers fetch it on every page; it is not an access attempt worth an audit row.
    assert client.get("/favicon.ico").status_code == 204
    assert audit_rows() == []
    # Any other unknown path still goes through the API-key gate, and is audited.
    assert client.get("/robots.txt").status_code == 401
    assert [row["decision"] for row in audit_rows()] == ["unauthenticated"]
