"""Tests for generator/openapi_parser.py with a small made-up spec (no network, no ERPNext).

The snapshot fixtures/shop_api_tools.json was generated once and read line by line; if a
change to the parser alters it, the diff shows exactly what agents would now see.
"""

import copy
import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from generator.generate import REPO_ROOT, build_registry, validate_registry
from generator.openapi_parser import SpecError, build_tools

FIXTURES = Path(__file__).parent / "fixtures"
SPEC = yaml.safe_load((FIXTURES / "shop_api.yaml").read_text(encoding="utf-8"))
CONFIG = {
    "system": "shop",
    "spec": "tests/generator/fixtures/shop_api.yaml",
    "response_field": "data",
}


def tools_by_name(spec=SPEC) -> dict:
    return {tool["name"]: tool for tool in build_tools(spec, CONFIG)}


def broken(change) -> dict:
    spec = copy.deepcopy(SPEC)
    change(spec)
    return spec


def test_matches_the_reviewed_snapshot():
    expected = json.loads((FIXTURES / "shop_api_tools.json").read_text(encoding="utf-8"))
    assert build_tools(SPEC, CONFIG) == expected


def test_output_is_deterministic():
    assert json.dumps(build_tools(SPEC, CONFIG)) == json.dumps(
        build_tools(copy.deepcopy(SPEC), CONFIG)
    )


def test_get_is_a_read_and_every_other_method_is_a_write():
    tools = tools_by_name()
    assert {name for name, tool in tools.items() if not tool["write"]} == {
        "shop_list_shops",
        "shop_get_shop",
    }
    assert {name for name, tool in tools.items() if tool["write"]} == {
        "shop_create_shop",
        "shop_update_shop",
        "shop_delete_shop",
    }


def test_names_carry_the_system_prefix():
    assert all(
        tool["name"].startswith("shop_") and tool["system"] == "shop"
        for tool in build_tools(SPEC, CONFIG)
    )


def test_path_level_parameters_apply_to_every_operation_and_are_required():
    for name in ("shop_get_shop", "shop_update_shop", "shop_delete_shop"):
        schema = tools_by_name()[name]["input_schema"]
        assert schema["required"][0] == "shop_id"
        assert schema["properties"]["shop_id"] == {"type": "integer", "minimum": 1}


def test_refs_are_inlined_so_each_schema_stands_alone():
    text = json.dumps(build_tools(SPEC, CONFIG))
    assert "$ref" not in text
    create = tools_by_name()["shop_create_shop"]["input_schema"]
    assert create["properties"]["kind"] == {"enum": ["retail", "wholesale"]}
    assert create["required"] == ["name"]


def test_json_content_query_parameters_are_marked_for_json_encoding():
    params = tools_by_name()["shop_list_shops"]["binding"]["params"]
    assert {"name": "filters", "in": "query", "json": True} in params
    assert {"name": "city", "in": "query"} in params


def test_updates_need_a_field_besides_the_id():
    validator = Draft202012Validator(tools_by_name()["shop_update_shop"]["input_schema"])
    assert not validator.is_valid({"shop_id": 3})
    assert validator.is_valid({"shop_id": 3, "name": "Kaveri Stores"})


def test_only_writes_on_an_existing_resource_preview_its_current_state():
    tools = tools_by_name()
    assert tools["shop_update_shop"]["binding"]["current_state_path"] == "/shops/{shop_id}"
    assert tools["shop_create_shop"]["binding"]["current_state_path"] is None
    assert "current_state_path" not in tools["shop_get_shop"]["binding"]


def test_every_input_schema_is_valid_json_schema_and_closed():
    for tool in build_tools(SPEC, CONFIG):
        Draft202012Validator.check_schema(tool["input_schema"])
        assert tool["input_schema"]["additionalProperties"] is False


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s.update(openapi="3.0.3"), "Only OpenAPI 3.1"),
        (lambda s: s["paths"]["/shops"]["get"].update(operationId="listShops"), "snake_case"),
        (lambda s: s["paths"]["/shops"]["get"].update(description="List."), "description"),
        (lambda s: s["paths"]["/shops"]["post"].update(operationId="list_shops"), "used twice"),
        (
            lambda s: s["paths"]["/shops"]["get"]["parameters"].append(
                {"name": "X-Token", "in": "header", "schema": {"type": "string"}}
            ),
            "header parameters are not supported",
        ),
        (
            lambda s: s["paths"]["/shops"]["get"]["parameters"].append(
                {"name": "city", "in": "query", "schema": {"type": "string"}}
            ),
            "two arguments are called city",
        ),
        (
            lambda s: s["paths"]["/shops"]["get"]["parameters"].append(
                {"$ref": "https://example.com/spec.yaml#/x"}
            ),
            "Only local",
        ),
        (
            lambda s: s["paths"]["/shops"]["get"]["parameters"].append(
                {"$ref": "#/components/parameters/missing"}
            ),
            "points at nothing",
        ),
    ],
)
def test_unsupported_or_broken_specs_stop_the_generator(change, message):
    with pytest.raises(SpecError, match=message):
        build_tools(broken(change), CONFIG)


def test_the_erpnext_spec_gives_nine_valid_tools():
    spec = yaml.safe_load(
        (REPO_ROOT / "connectors/erpnext/openapi.yaml").read_text(encoding="utf-8")
    )
    config = {
        "system": "erpnext",
        "spec": "connectors/erpnext/openapi.yaml",
        "response_field": "data",
    }
    registry = build_registry(
        [], {"system": "demo", "database": "x", "write_tables": []}, [config], {"erpnext": spec}
    )
    validate_registry(registry)
    names = [tool["name"] for tool in registry["tools"]]
    assert len(names) == 9 and all(name.startswith("erpnext_") for name in names)


def test_personal_data_fields_are_never_erpnext_filters():
    spec = yaml.safe_load(
        (REPO_ROOT / "connectors/erpnext/openapi.yaml").read_text(encoding="utf-8")
    )
    config = {"system": "erpnext", "spec": "x", "response_field": "data"}
    for tool in build_tools(spec, config):
        filters = tool["input_schema"]["properties"].get("filters", {}).get("properties", {})
        assert not {"mobile_no", "email_id", "tax_id"} & set(filters), tool["name"]
