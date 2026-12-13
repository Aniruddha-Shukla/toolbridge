"""Phase 3 acceptance: start the real gateway over HTTP, then list and call tools with the
official MCP client, the same way Claude Code talks to it.
"""

import asyncio
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import Client

from gateway.main import create_app


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def gateway_url(seed_counts):
    """Run uvicorn in a background thread for the tests in this file."""
    port = free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning")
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


def run(coroutine):
    return asyncio.run(coroutine)


def test_health_check(gateway_url):
    response = httpx.get(f"{gateway_url}/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "tools": 10}


def test_client_lists_only_read_tools(gateway_url):
    async def list_names():
        async with Client(f"{gateway_url}/mcp") as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    names = run(list_names())
    assert len(names) == 10
    assert "search_customers" in names
    assert not any(name.startswith(("create_", "update_")) for name in names)


def test_client_calls_a_tool(gateway_url):
    async def call():
        async with Client(f"{gateway_url}/mcp") as client:
            return await client.call_tool("search_customers", {"city": "Mandya", "limit": 5})

    result = run(call())
    assert not result.is_error
    assert 1 <= result.structured_content["row_count"] <= 5
    assert all(row["city"] == "Mandya" for row in result.structured_content["rows"])


def test_errors_come_back_as_tool_errors_not_crashes(gateway_url):
    async def call():
        async with Client(f"{gateway_url}/mcp") as client:
            return await client.call_tool("get_orders_by_id", {"id": "seven"})

    result = run(call())
    assert result.is_error
    assert "Invalid arguments" in result.content[0].text
