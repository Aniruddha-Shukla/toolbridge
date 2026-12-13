"""Tests for connectors/http.py with a fake ERPNext (httpx.MockTransport): no network.

Every request the connector sends is recorded, so the tests can check exactly what
leaves the gateway: method, path, query, body and headers.
"""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from connectors.base import NoSuchRow
from connectors.erpnext import WHOAMI_PATH, auth_header
from connectors.http import HttpConnector, UpstreamError
from gateway.registry import load_registry
from gateway.settings import DEFAULT_REGISTRY_FILE

SERVICE_HEADER = auth_header("service-key", "service-secret")
REGISTRY = load_registry(DEFAULT_REGISTRY_FILE, ["erpnext"])
CUSTOMER = {"name": "Kaveri Stores", "customer_name": "Kaveri Stores", "mobile_no": "+919000000001"}


def binding(tool_name: str) -> dict:
    return REGISTRY.tools[tool_name].binding


class FakeErpnext:
    """Answers like ERPNext and remembers every request it was sent."""

    def __init__(self):
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.raw_path.decode().split("?")[0]
        if path == WHOAMI_PATH:
            return httpx.Response(200, json={"message": "toolbridge-reader@example.com"})
        if path == "/api/resource/Customer" and request.method == "GET":
            return httpx.Response(200, json={"data": [CUSTOMER]})
        if path == "/api/resource/Customer/Kaveri%20Stores":
            return httpx.Response(200, json={"data": {**CUSTOMER, "method_seen": request.method}})
        if path == "/api/resource/Customer" and request.method == "POST":
            return httpx.Response(
                200, json={"data": {"name": "New Shop", **json.loads(request.content)}}
            )
        if path.startswith("/api/resource/Customer/"):
            return httpx.Response(404, json={"exc_type": "DoesNotExistError"})
        return httpx.Response(
            417,
            json={
                "exception": "frappe.exceptions.ValidationError: Bad   filter\nfield",
                "exc": '["Traceback (most recent call last):\\n  File secret.py"]',
            },
        )


@pytest.fixture
def fake():
    return FakeErpnext()


@pytest.fixture
def connector(fake):
    connector = HttpConnector(
        "http://erpnext.test", SERVICE_HEADER, WHOAMI_PATH, transport=httpx.MockTransport(fake)
    )
    yield connector
    connector.close()


def test_list_sends_json_filters_and_fields_and_unwraps_data(connector, fake):
    arguments = {
        "filters": {"customer_name": ["like", "%kaveri%"]},
        "fields": ["name", "customer_name"],
        "limit_page_length": 5,
    }
    rows = connector.run_read(binding("erpnext_list_customers"), arguments)
    assert rows == [CUSTOMER]
    query = parse_qs(fake.requests[-1].url.query.decode())
    assert json.loads(query["filters"][0]) == {"customer_name": ["like", "%kaveri%"]}
    assert json.loads(query["fields"][0]) == ["name", "customer_name"]
    assert query["limit_page_length"] == ["5"]


def test_get_returns_one_row(connector):
    rows = connector.run_read(binding("erpnext_get_customer"), {"name": "Kaveri Stores"})
    assert rows[0]["name"] == "Kaveri Stores"


def test_path_values_cannot_escape_their_segment(connector, fake):
    with pytest.raises(NoSuchRow):
        connector.run_read(binding("erpnext_get_customer"), {"name": "../../User/Administrator"})
    assert (
        fake.requests[-1].url.raw_path == b"/api/resource/Customer/..%2F..%2FUser%2FAdministrator"
    )


def test_only_arguments_named_by_the_binding_are_sent(connector, fake):
    connector.run_read(binding("erpnext_get_customer"), {"name": "Kaveri Stores", "debug": 1})
    assert fake.requests[-1].url.query == b""


def test_missing_record_is_no_such_row(connector):
    with pytest.raises(NoSuchRow, match="Nobody"):
        connector.run_read(binding("erpnext_get_customer"), {"name": "Nobody"})


def test_error_answers_keep_the_short_message_but_never_the_traceback(connector):
    with pytest.raises(UpstreamError) as caught:
        connector.run_read(binding("erpnext_list_items"), {})
    message = str(caught.value)
    assert message == "The API answered 417: frappe.exceptions.ValidationError: Bad filter field"
    assert "Traceback" not in message


def test_update_preview_reads_the_current_record_and_sends_no_write(connector, fake):
    preview = connector.preview_write(
        binding("erpnext_update_customer"), {"name": "Kaveri Stores", "territory": "India"}
    )
    assert preview["operation"] == "PUT"
    assert preview["path"] == "/api/resource/Customer/Kaveri%20Stores"
    assert preview["body"] == {"territory": "India"}
    assert preview["rows_now"][0]["customer_name"] == "Kaveri Stores"
    assert [request.method for request in fake.requests] == ["GET"]


def test_create_preview_sends_nothing(connector, fake):
    preview = connector.preview_write(
        binding("erpnext_create_customer"), {"customer_name": "New Shop"}
    )
    assert preview["rows_now"] == [] and preview["body"] == {"customer_name": "New Shop"}
    assert fake.requests == []


def test_preview_of_a_missing_record_is_no_such_row(connector):
    with pytest.raises(NoSuchRow):
        connector.preview_write(
            binding("erpnext_update_customer"), {"name": "Nobody", "territory": "India"}
        )


def test_run_write_sends_the_body_as_json(connector, fake):
    rows = connector.run_write(binding("erpnext_create_customer"), {"customer_name": "New Shop"})
    assert rows[0]["customer_name"] == "New Shop"
    sent = fake.requests[-1]
    assert sent.method == "POST" and json.loads(sent.content) == {"customer_name": "New Shop"}


def test_reads_and_writes_refuse_the_wrong_kind_of_binding(connector):
    with pytest.raises(ValueError):
        connector.run_read(binding("erpnext_create_customer"), {"customer_name": "x"})
    with pytest.raises(ValueError):
        connector.run_write(binding("erpnext_get_customer"), {"name": "x"})


def test_start_checks_the_service_key_works(connector):
    connector.start([tool.binding for tool in REGISTRY.tools.values()])
    assert connector.current_user() == "toolbridge-reader@example.com"


def test_start_refuses_a_postgres_binding(connector):
    with pytest.raises(ValueError, match="postgres"):
        connector.start([{"connector": "postgres"}])


# --- no passthrough: the security invariant for the HTTP connector -------------------


def test_only_the_service_account_header_is_ever_sent(connector, fake, monkeypatch):
    """Whatever the caller sent the gateway, ERPNext sees only the gateway's own key."""
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.test:3128")  # ignored: trust_env=False
    caller_key = "tb_caller_secret_key_123"
    connector.run_read(binding("erpnext_list_customers"), {"filters": {"territory": caller_key}})
    connector.run_read(binding("erpnext_get_customer"), {"name": "Kaveri Stores"})
    connector.preview_write(
        binding("erpnext_update_customer"), {"name": "Kaveri Stores", "tax_id": "x"}
    )
    connector.run_write(binding("erpnext_create_customer"), {"customer_name": "New Shop"})
    assert fake.requests
    for request in fake.requests:
        assert request.headers["authorization"] == SERVICE_HEADER
        assert request.url.host == "erpnext.test"
        allowed = {"host", "accept", "accept-encoding", "connection", "user-agent", "authorization"}
        allowed |= {"content-length", "content-type"} if request.method != "GET" else set()
        assert set(request.headers) <= allowed, set(request.headers) - allowed
        assert caller_key not in str(request.headers)


def test_the_connector_has_no_way_to_receive_request_headers():
    import inspect

    for method in ("run_read", "preview_write", "run_write"):
        parameters = inspect.signature(getattr(HttpConnector, method)).parameters
        assert list(parameters) == ["self", "binding", "arguments"]
