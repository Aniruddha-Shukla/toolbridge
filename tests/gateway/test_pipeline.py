"""Tests for gateway/pipeline.py: tool lookup, write refusal and argument validation."""

import pytest

from connectors.postgres import PostgresConnector
from gateway.pipeline import Pipeline, ToolCallError
from gateway.registry import load_registry
from gateway.settings import load_settings


@pytest.fixture(scope="module")
def pipeline(seed_counts):
    settings = load_settings()
    registry = load_registry(settings.registry_file)
    connector = PostgresConnector.connect(
        settings.postgres_host,
        settings.postgres_port,
        settings.reader_user,
        settings.reader_password,
        registry.database,
    )
    connector.load_schema()
    yield Pipeline(registry=registry, connector=connector)
    connector.engine.dispose()


def test_visible_tools_are_read_only(pipeline):
    assert pipeline.visible_tools()
    assert not any(tool.write for tool in pipeline.visible_tools())


def test_unknown_tool_is_refused(pipeline):
    with pytest.raises(ToolCallError, match="Unknown tool"):
        pipeline.run_call("drop_everything", {})


def test_write_tools_are_refused_until_approvals_exist(pipeline):
    with pytest.raises(ToolCallError, match="not enabled"):
        pipeline.run_call("update_orders", {"id": 1, "status": "shipped"})


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("get_orders_by_id", {}, "'id' is a required property"),
        ("get_orders_by_id", {"id": "seven"}, "is not of type 'integer'"),
        ("search_orders", {"status": "lost"}, "is not one of"),
        ("search_orders", {"order_date_from": "31/12/2026"}, "is not a 'date'"),
        ("search_orders", {"limit": 51}, "greater than the maximum"),
        ("search_orders", {"customer_name": "x"}, "Additional properties"),
    ],
)
def test_bad_arguments_get_a_readable_error(pipeline, tool, arguments, message):
    with pytest.raises(ToolCallError, match="Invalid arguments") as raised:
        pipeline.run_call(tool, arguments)
    assert message in str(raised.value)


def test_default_limit_is_applied(pipeline):
    assert len(pipeline.run_call("search_orders", {})) == 20


def test_customers_with_more_than_five_orders_can_be_found(pipeline):
    """The build kit's demo question, answered with two tools the way an agent would."""
    orders = []
    for offset in range(0, 1000, 50):
        orders += pipeline.run_call("search_orders", {"limit": 50, "offset": offset})
    counts = {}
    for order in orders:
        counts[order["customer_id"]] = counts.get(order["customer_id"], 0) + 1
    busy = [customer_id for customer_id, count in counts.items() if count > 5]
    assert busy
    customer = pipeline.run_call("get_customers_by_id", {"id": busy[0]})[0]
    assert customer["id"] == busy[0]
