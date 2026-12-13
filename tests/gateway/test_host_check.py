"""Tests for the MCP endpoint's Host check (gateway.main.host_check) and for
TOOLBRIDGE_PUBLIC_HOST parsing (gateway.settings.parse_public_host). A deployed gateway
must accept its own public hostname and nothing else (DNS-rebinding protection)."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from gateway.main import create_app
from gateway.settings import parse_public_host

PUBLIC_HOST = "toolbridge-demo.onrender.com"
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}


def list_tools(client: TestClient, key: str, host: str, origin: str | None = None):
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": "application/json, text/event-stream",
        "Host": host,
    }
    if origin:
        headers["Origin"] = origin
    return client.post("/mcp", json=LIST_TOOLS, headers=headers)


@pytest.fixture(scope="module")
def deployed(seed_counts, gateway_db_ready, test_settings):
    settings = dataclasses.replace(test_settings, public_host=PUBLIC_HOST)
    with TestClient(create_app(settings)) as client:
        yield client


def test_the_public_host_is_accepted(deployed, test_keys):
    response = list_tools(deployed, test_keys["vera"], PUBLIC_HOST, f"https://{PUBLIC_HOST}")
    assert response.status_code == 200
    assert len(response.json()["result"]["tools"]) == 10


def test_other_hosts_and_origins_are_refused(deployed, test_keys):
    assert list_tools(deployed, test_keys["vera"], "attacker.example.com").status_code == 421
    refused = list_tools(deployed, test_keys["vera"], PUBLIC_HOST, "https://attacker.example.com")
    assert refused.status_code == 403


def test_localhost_still_works_when_deployed(deployed, test_keys):
    assert list_tools(deployed, test_keys["vera"], "127.0.0.1:8000").status_code == 200


def test_without_a_public_host_only_localhost_is_accepted(seed_counts, test_settings, test_keys):
    with TestClient(create_app(test_settings)) as client:
        assert list_tools(client, test_keys["vera"], PUBLIC_HOST).status_code == 421
        assert list_tools(client, test_keys["vera"], "localhost:8000").status_code == 200


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", None), ("  ", None), ("ToolBridge-Demo.onrender.com", PUBLIC_HOST)],
)
def test_public_host_parsing(value, expected):
    assert parse_public_host(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://toolbridge-demo.onrender.com",
        "toolbridge-demo.onrender.com:443",
        "a/b.com",
        "*",
        "localhost",
    ],
)
def test_public_host_must_be_a_bare_hostname(value):
    with pytest.raises(RuntimeError, match="bare hostname"):
        parse_public_host(value)
