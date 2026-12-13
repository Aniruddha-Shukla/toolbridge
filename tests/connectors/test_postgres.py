"""Tests for connectors/postgres.py against the seeded demo database."""

import inspect

import pytest

from connectors.postgres import BindingError, PostgresConnector
from gateway.registry import load_registry
from gateway.settings import load_settings


@pytest.fixture(scope="module")
def registry():
    return load_registry(load_settings().registry_file, ["demo"])


@pytest.fixture(scope="module")
def connector(seed_counts, registry):
    settings = load_settings()
    connector = PostgresConnector.connect(
        settings.postgres_host,
        settings.postgres_port,
        settings.reader_user,
        settings.reader_password,
        registry.systems["demo"]["database"],
    )
    connector.load_schema()
    yield connector
    connector.engine.dispose()


def binding(registry, tool_name):
    return registry.tools[tool_name].binding


def test_connects_as_the_select_only_role(connector):
    assert connector.current_user() == "tb_reader"


def test_every_registry_binding_matches_the_live_schema(connector, registry):
    connector.check_bindings([tool.binding for tool in registry.tools.values()])


def test_unknown_column_in_a_binding_is_rejected(connector, registry):
    broken = {**binding(registry, "demo_search_customers"), "columns": ["id", "salary"]}
    with pytest.raises(BindingError, match="salary"):
        connector.check_bindings([broken])


def test_get_by_id_returns_one_row(connector, registry):
    rows = connector.run_read(binding(registry, "demo_get_customers_by_id"), {"id": 1})
    assert len(rows) == 1 and rows[0]["id"] == 1


def test_search_respects_limit_and_orders_by_id(connector, registry):
    rows = connector.run_read(binding(registry, "demo_search_customers"), {"limit": 5})
    assert [row["id"] for row in rows] == sorted(row["id"] for row in rows)
    assert len(rows) == 5


def test_search_never_returns_more_than_max_limit(connector, registry):
    rows = connector.run_read(binding(registry, "demo_search_order_items"), {"limit": 10_000})
    assert len(rows) == 50


def test_contains_filter_is_case_insensitive(connector, registry):
    rows = connector.run_read(binding(registry, "demo_search_customers"), {"city": "mandya"})
    assert rows and all(row["city"] == "Mandya" for row in rows)


def test_enum_and_date_range_filters(connector, registry):
    arguments = {"status": "unpaid", "due_date_to": "2026-06-30", "limit": 50}
    rows = connector.run_read(binding(registry, "demo_search_invoices"), arguments)
    assert rows
    assert all(row["status"] == "unpaid" and row["due_date"] <= "2026-06-30" for row in rows)


def test_sql_injection_is_treated_as_data(connector, registry, seed_counts):
    attack = "x'; DROP TABLE customers; --"
    rows = connector.run_read(binding(registry, "demo_search_customers"), {"business_name": attack})
    assert rows == []
    # The table is still there and still full.
    everyone = connector.run_read(binding(registry, "demo_search_customers"), {"limit": 50})
    assert len(everyone) == 50


def test_like_wildcards_typed_by_the_agent_match_literally(connector, registry):
    rows = connector.run_read(binding(registry, "demo_search_customers"), {"business_name": "%"})
    assert rows == []


def test_values_are_json_ready(connector, registry):
    row = connector.run_read(binding(registry, "demo_get_invoices_by_id"), {"id": 1})[0]
    assert isinstance(row["total_amount"], float)
    assert isinstance(row["invoice_date"], str)


@pytest.mark.parametrize("method", ["run_read", "build_write", "preview_write", "run_write"])
def test_connector_never_receives_request_headers_or_credentials(method):
    """The no-passthrough rule: connector methods only get a binding and validated
    arguments, never headers, an API key or the caller."""
    parameters = list(inspect.signature(getattr(PostgresConnector, method)).parameters)
    assert parameters == ["self", "binding", "arguments"]
