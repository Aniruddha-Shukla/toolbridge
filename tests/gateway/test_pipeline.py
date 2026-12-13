"""Tests for gateway/pipeline.py: policy enforcement, tool lists per role, argument checks
and reads. Approvals and the audit log have their own test files."""

import pytest

from gateway.pipeline import ToolCallError


@pytest.fixture
def pipeline(gateway, clean_gateway_db):
    return gateway.pipeline


def visible_names(pipeline, caller) -> set[str]:
    return {tool.name for tool in pipeline.visible_tools(caller)}


def test_viewer_sees_only_read_tools(pipeline, callers):
    names = visible_names(pipeline, callers["vera"])
    assert len(names) == 10
    assert not any(name.startswith(("demo_create_", "demo_update_")) for name in names)


def test_sales_sees_reads_and_its_three_writes(pipeline, callers):
    names = visible_names(pipeline, callers["sam"])
    assert len(names) == 13
    assert "demo_update_customers" not in names


def test_admin_sees_every_tool(pipeline, callers, gateway):
    assert visible_names(pipeline, callers["ada"]) == set(gateway.registry.tools)


def test_role_without_rules_sees_nothing_and_can_call_nothing(pipeline, callers):
    assert visible_names(pipeline, callers["ivy"]) == set()
    with pytest.raises(ToolCallError, match="may not call"):
        pipeline.run_call(callers["ivy"], "demo_search_products", {})


def test_unknown_tool_is_refused(pipeline, callers):
    with pytest.raises(ToolCallError, match="Unknown tool"):
        pipeline.run_call(callers["ada"], "drop_everything", {})


def test_viewer_is_denied_a_write(pipeline, callers):
    with pytest.raises(ToolCallError, match="may not call demo_create_orders"):
        pipeline.run_call(
            callers["vera"],
            "demo_create_orders",
            {"customer_id": 1, "order_date": "2026-12-01", "status": "pending"},
        )


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("demo_get_orders_by_id", {}, "'id' is a required property"),
        ("demo_get_orders_by_id", {"id": "seven"}, "is not of type 'integer'"),
        ("demo_search_orders", {"status": "lost"}, "is not one of"),
        ("demo_search_orders", {"order_date_from": "31/12/2026"}, "is not a 'date'"),
        ("demo_search_orders", {"limit": 51}, "greater than the maximum"),
        ("demo_search_orders", {"customer_name": "x"}, "Additional properties"),
    ],
)
def test_bad_arguments_get_a_readable_error(pipeline, callers, tool, arguments, message):
    with pytest.raises(ToolCallError, match="Invalid arguments") as raised:
        pipeline.run_call(callers["vera"], tool, arguments)
    assert message in str(raised.value)


def test_default_limit_is_applied(pipeline, callers):
    result = pipeline.run_call(callers["vera"], "demo_search_orders", {})
    assert result["row_count"] == len(result["rows"]) == 20


def test_customers_with_more_than_five_orders_can_be_found(pipeline, callers):
    """The build kit's demo question, answered with two tools the way an agent would."""
    orders = []
    for offset in range(0, 1000, 50):
        result = pipeline.run_call(
            callers["vera"], "demo_search_orders", {"limit": 50, "offset": offset}
        )
        orders += result["rows"]
    counts = {}
    for order in orders:
        counts[order["customer_id"]] = counts.get(order["customer_id"], 0) + 1
    busy = [customer_id for customer_id, count in counts.items() if count > 5]
    assert busy
    customer = pipeline.run_call(callers["vera"], "demo_get_customers_by_id", {"id": busy[0]})
    assert customer["rows"][0]["id"] == busy[0]


# --- per-stage timings (Phase 8 latency report) -------------------------------------


@pytest.fixture
def timings(pipeline):
    """Collects (tool, stages) for every call while a test runs."""
    collected = []
    pipeline.on_timings = lambda tool, stages: collected.append((tool, stages))
    yield collected
    pipeline.on_timings = None


def test_a_read_is_timed_in_every_stage(pipeline, callers, timings):
    pipeline.run_call(callers["vera"], "demo_search_products", {"limit": 3})
    tool, stages = timings[0]
    assert tool == "demo_search_products"
    assert set(stages) == {"policy", "execute", "masking", "audit", "total"}
    assert all(ms >= 0 for ms in stages.values())
    assert stages["total"] >= sum(ms for name, ms in stages.items() if name != "total")


def test_a_refused_call_is_timed_without_execute(pipeline, callers, timings):
    with pytest.raises(ToolCallError):
        pipeline.run_call(callers["vera"], "demo_create_orders", {"customer_id": 1})
    assert set(timings[0][1]) == {"policy", "masking", "audit", "total"}


def test_a_write_is_timed_as_an_approval_request(pipeline, callers, timings):
    pending = pipeline.run_call(
        callers["ada"], "demo_update_orders", {"id": 1, "status": "shipped"}
    )
    assert "approval_request" in timings[0][1] and "execute" not in timings[0][1]
    # Don't leave a pending request in the local database (it shows in the admin UI).
    pipeline.approvals.reject(callers["abe"], pending["approval_id"])
