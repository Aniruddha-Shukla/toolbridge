"""Acceptance tests for Phase 2: the generated tools/registry.json against the live schema.

Needs Postgres running and seeded (the shared `seed_counts` fixture does the seeding).
"""

import json

import pytest
from jsonschema import Draft202012Validator

from generator.generate import (
    REGISTRY_FILE,
    apply_overrides,
    generate,
    load_config,
    load_openapi_systems,
    load_overrides,
    validate_registry,
)

DEMO_TABLES = ["customers", "invoices", "order_items", "orders", "products"]


@pytest.fixture(scope="module")
def generated_text(seed_counts) -> str:
    return generate(load_config(), load_overrides(), load_openapi_systems())


@pytest.fixture(scope="module")
def registry(generated_text) -> dict:
    return json.loads(generated_text)


@pytest.fixture(scope="module")
def tools(registry) -> dict:
    return {tool["name"]: tool for tool in registry["tools"]}


def test_committed_registry_matches_schema():
    validate_registry(json.loads(REGISTRY_FILE.read_text(encoding="utf-8")))


def test_committed_registry_is_up_to_date(generated_text):
    """If this fails, run `uv run python -m generator.generate` and commit the diff."""
    assert REGISTRY_FILE.read_text(encoding="utf-8") == generated_text


def test_generating_twice_gives_identical_text(generated_text):
    assert generate(load_config(), load_overrides(), load_openapi_systems()) == generated_text


@pytest.mark.parametrize("table", DEMO_TABLES)
def test_every_table_got_read_tools(tools, table):
    assert not tools[f"demo_get_{table}_by_id"]["write"]
    assert not tools[f"demo_search_{table}"]["write"]


def test_only_customers_and_orders_have_write_tools(tools):
    write_tools = sorted(
        name for name, tool in tools.items() if tool["write"] and tool["system"] == "demo"
    )
    assert write_tools == [
        "demo_create_customers",
        "demo_create_orders",
        "demo_update_customers",
        "demo_update_orders",
    ]


def test_input_schemas_are_valid_closed_and_limits_capped(tools):
    for tool in tools.values():
        schema = tool["input_schema"]
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False
        if "limit" in schema["properties"]:
            assert schema["properties"]["limit"]["maximum"] <= 50


def test_pii_columns_are_never_search_filters(tools):
    pii = set(load_config()["pii_columns"]["customers"])
    search_params = set(tools["demo_search_customers"]["input_schema"]["properties"])
    filtered_columns = {f["column"] for f in tools["demo_search_customers"]["binding"]["filters"]}
    assert not pii & search_params
    assert not pii & filtered_columns


def test_descriptions_have_an_example_call(tools):
    for name, tool in tools.items():
        assert f"Example call: {name}(" in tool["description"], name


def test_status_filters_list_allowed_values(tools):
    status = tools["demo_search_orders"]["input_schema"]["properties"]["status"]
    assert status["enum"] == ["pending", "confirmed", "shipped", "delivered", "cancelled"]


def test_overrides_change_only_descriptions(registry):
    changed = json.loads(json.dumps(registry))
    apply_overrides(changed, {"demo_search_orders": "  Find orders by customer, date or status.  "})
    before = {tool["name"]: tool for tool in registry["tools"]}
    after = {tool["name"]: tool for tool in changed["tools"]}
    assert after["demo_search_orders"]["description"] == "Find orders by customer, date or status."
    after["demo_search_orders"]["description"] = before["demo_search_orders"]["description"]
    assert after == before  # names, schemas, bindings and other tools untouched


def test_override_for_an_unknown_tool_is_an_error(registry):
    with pytest.raises(ValueError, match="unknown tools"):
        apply_overrides(json.loads(json.dumps(registry)), {"delete_customers": "Deletes."})


@pytest.mark.parametrize(
    "content",
    ["[]", "tools: [a, b]", "tools: {}\nextra: 1", "tools:\n  demo_search_orders: ''"],
)
def test_malformed_overrides_file_is_an_error(tmp_path, content):
    path = tmp_path / "overrides.yaml"
    path.write_text(content)
    with pytest.raises(ValueError):
        load_overrides(path)


def test_missing_overrides_file_means_no_overrides(tmp_path):
    assert load_overrides(tmp_path / "missing.yaml") == {}
