"""End-to-end tests: start the real gateway over HTTP, then talk to it with the official
MCP client, the same way Claude Code does, sending an API key like
`claude mcp add ... --header "Authorization: Bearer <key>"` would.

Phase 3: list and call tools. Phase 4: the API-key gate, per-role tool lists, a denied
write that is logged, and no API key ever stored by the gateway.
"""

import asyncio
import dataclasses
import json
import socket
import threading
import time

import httpx
import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from demo_db.db import GATEWAY_DB, connect_as_admin
from gateway.main import create_app
from gateway.policy import PolicyError


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def gateway_url(seed_counts, gateway_db_ready, test_settings):
    """Run uvicorn in a background thread for the tests in this file."""
    port = free_port()
    app = create_app(test_settings)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "gateway did not start"
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def mcp_client(gateway_url: str, api_key: str) -> Client:
    """An MCP client that sends `Authorization: Bearer <api_key>` on every request."""
    http_client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    return Client(streamable_http_client(f"{gateway_url}/mcp", http_client=http_client))


def list_tool_names(gateway_url, api_key) -> set[str]:
    async def run():
        async with mcp_client(gateway_url, api_key) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    return asyncio.run(run())


def call_tool(gateway_url, api_key, name, arguments):
    async def run():
        async with mcp_client(gateway_url, api_key) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


def test_health_check_needs_no_key(gateway_url):
    response = httpx.get(f"{gateway_url}/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "tools": 14}


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer tb_not-a-real-key"}, {"Authorization": "tb_no-bearer"}],
    ids=["no key", "wrong key", "no Bearer prefix"],
)
def test_missing_or_wrong_key_gets_401_and_is_audited(
    gateway_url, clean_gateway_db, audit_rows, headers
):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    response = httpx.post(
        f"{gateway_url}/mcp",
        json=body,
        headers={**headers, "Accept": "application/json, text/event-stream"},
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")

    rows = audit_rows()
    assert len(rows) == 1
    assert (rows[0]["decision"], rows[0]["status"]) == ("unauthenticated", "refused")
    assert rows[0]["user_name"] is None


def test_each_role_sees_only_the_tools_it_may_call(gateway_url, test_keys):
    viewer = list_tool_names(gateway_url, test_keys["vera"])
    sales = list_tool_names(gateway_url, test_keys["sam"])
    admin = list_tool_names(gateway_url, test_keys["ada"])
    assert len(viewer) == 10
    assert not any(n.startswith(("demo_create_", "demo_update_")) for n in viewer)
    assert len(sales) == 13 and "demo_update_customers" not in sales
    assert len(admin) == 14
    assert list_tool_names(gateway_url, test_keys["ivy"]) == set()


def test_viewer_reads_through_the_gateway(gateway_url, test_keys):
    result = call_tool(gateway_url, test_keys["vera"], "demo_search_customers", {"city": "Mandya"})
    assert not result.is_error
    assert all(row["city"] == "Mandya" for row in result.structured_content["rows"])


def test_results_over_mcp_are_masked_for_a_viewer_and_not_for_an_admin(gateway_url, test_keys):
    """Step 5 over the real transport: what leaves the gateway (structured and text content)."""
    as_viewer = call_tool(gateway_url, test_keys["vera"], "demo_get_customers_by_id", {"id": 1})
    as_admin = call_tool(gateway_url, test_keys["ada"], "demo_get_customers_by_id", {"id": 1})
    raw_aadhaar = as_admin.structured_content["rows"][0]["aadhaar"]
    assert raw_aadhaar.isdigit() and len(raw_aadhaar) == 12
    assert as_viewer.structured_content["rows"][0]["aadhaar"] == "XXXX XXXX " + raw_aadhaar[-4:]
    assert raw_aadhaar not in str(as_viewer.content)


def test_viewer_is_denied_create_orders_and_the_denial_is_logged(
    gateway_url, test_keys, clean_gateway_db, audit_rows
):
    """The build kit's Phase 4 acceptance test, end to end over MCP."""
    new_order = {"customer_id": 1, "order_date": "2026-12-12", "status": "pending"}
    result = call_tool(gateway_url, test_keys["vera"], "demo_create_orders", new_order)

    assert result.is_error
    assert "may not call demo_create_orders" in result.content[0].text
    rows = audit_rows()
    assert len(rows) == 1
    denial = rows[0]
    assert (denial["user_name"], denial["role"], denial["tool"]) == (
        "vera",
        "viewer",
        "demo_create_orders",
    )
    assert (denial["decision"], denial["status"], denial["access"]) == (
        "denied",
        "refused",
        "write",
    )


def test_sales_write_comes_back_pending(gateway_url, test_keys, clean_gateway_db):
    result = call_tool(
        gateway_url, test_keys["sam"], "demo_update_orders", {"id": 3, "status": "shipped"}
    )
    assert not result.is_error
    assert result.structured_content["status"] == "pending_approval"
    assert result.structured_content["preview"]["rows_now"][0]["id"] == 3


def test_errors_come_back_as_tool_errors_not_crashes(gateway_url, test_keys):
    result = call_tool(gateway_url, test_keys["vera"], "demo_get_orders_by_id", {"id": "seven"})
    assert result.is_error
    assert "Invalid arguments" in result.content[0].text


def test_api_keys_are_never_stored_by_the_gateway(gateway_url, test_keys, clean_gateway_db):
    """No-passthrough: after calls of every kind, no key appears in any gateway table."""
    call_tool(gateway_url, test_keys["vera"], "demo_search_products", {"limit": 1})
    call_tool(gateway_url, test_keys["vera"], "demo_create_orders", {})
    call_tool(gateway_url, test_keys["sam"], "demo_update_orders", {"id": 3, "status": "shipped"})
    httpx.post(f"{gateway_url}/mcp", json={}, headers={"Authorization": "Bearer tb_guess"})

    with connect_as_admin(GATEWAY_DB) as conn:
        stored = json.dumps(
            [
                conn.execute("SELECT * FROM audit_log").fetchall(),
                conn.execute("SELECT * FROM approvals").fetchall(),
            ],
            default=str,
        )
    for name in ["vera", "sam", "ada"]:
        assert test_keys[name] not in stored
    assert "tb_guess" not in stored
    assert "Bearer" not in stored


def test_broken_policy_file_stops_the_gateway_from_starting(test_settings, tmp_path):
    broken = tmp_path / "policies.yaml"
    broken.write_text(
        "approver_roles: [admin]\nunmasked_pii_roles: []\nrules:\n  - {role: viewer, acess: read}\n"
    )
    with pytest.raises(PolicyError):
        create_app(dataclasses.replace(test_settings, policies_file=broken))
