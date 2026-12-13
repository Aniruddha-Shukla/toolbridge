"""Acceptance tests for Phase 2: the generated tools/registry.json against the live schema.

Needs Postgres running and seeded (the shared `seed_counts` fixture does the seeding).
"""

import json

import pytest
from jsonschema import Draft202012Validator

from generator.generate import REGISTRY_FILE, generate, load_config, validate_registry

DEMO_TABLES = ["customers", "invoices", "order_items", "orders", "products"]


@pytest.fixture(scope="module")
def generated_text(seed_counts) -> str:
    return generate(load_config())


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
    assert generate(load_config()) == generated_text


@pytest.mark.parametrize("table", DEMO_TABLES)
def test_every_table_got_read_tools(tools, table):
    assert not tools[f"get_{table}_by_id"]["write"]
    assert not tools[f"search_{table}"]["write"]


def test_only_customers_and_orders_have_write_tools(tools):
    write_tools = sorted(name for name, tool in tools.items() if tool["write"])
    assert write_tools == ["create_customers", "create_orders", "update_customers", "update_orders"]


def test_input_schemas_are_valid_closed_and_limits_capped(tools):
    for tool in tools.values():
        schema = tool["input_schema"]
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False
        if "limit" in schema["properties"]:
            assert schema["properties"]["limit"]["maximum"] <= 50


def test_pii_columns_are_never_search_filters(tools):
    pii = set(load_config()["pii_columns"]["customers"])
    search_params = set(tools["search_customers"]["input_schema"]["properties"])
    filtered_columns = {f["column"] for f in tools["search_customers"]["binding"]["filters"]}
    assert not pii & search_params
    assert not pii & filtered_columns


def test_descriptions_have_an_example_call(tools):
    for name, tool in tools.items():
        assert f"Example call: {name}(" in tool["description"], name


def test_status_filters_list_allowed_values(tools):
    status = tools["search_orders"]["input_schema"]["properties"]["status"]
    assert status["enum"] == ["pending", "confirmed", "shipped", "delivered", "cancelled"]
