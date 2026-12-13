"""Tests for gateway/registry.py: loading and validating tools/registry.json."""

import json

import pytest
from jsonschema import ValidationError

from gateway.registry import load_registry
from gateway.settings import DEFAULT_REGISTRY_FILE


def test_loads_the_committed_registry():
    registry = load_registry(DEFAULT_REGISTRY_FILE, ["demo"])
    assert registry.systems == {"demo": {"kind": "postgres", "database": "customer_demo"}}
    assert "demo_search_customers" in registry.tools


def test_only_the_named_systems_are_loaded():
    demo_only = load_registry(DEFAULT_REGISTRY_FILE, ["demo"])
    both = load_registry(DEFAULT_REGISTRY_FILE, ["demo", "erpnext"])
    assert {tool.system for tool in demo_only.tools.values()} == {"demo"}
    assert {tool.system for tool in both.tools.values()} == {"demo", "erpnext"}
    assert "erpnext_list_customers" in both.tools
    assert all(name.startswith(tool.system + "_") for name, tool in both.tools.items())


def test_unknown_system_stops_loading():
    with pytest.raises(ValueError, match="sap"):
        load_registry(DEFAULT_REGISTRY_FILE, ["demo", "sap"])


def test_tool_without_its_system_prefix_stops_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    raw["tools"][0]["name"] = "get_customers_by_id"
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="must start with demo_"):
        load_registry(path, ["demo"])


def test_tool_with_the_wrong_connector_for_its_system_stops_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    erpnext_tool = next(tool for tool in raw["tools"] if tool["system"] == "erpnext")
    erpnext_tool["system"] = "demo"
    erpnext_tool["name"] = "demo_" + erpnext_tool["name"]
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="wrong connector"):
        load_registry(path, ["demo"])


def test_read_tools_excludes_writes():
    names = {tool.name for tool in load_registry(DEFAULT_REGISTRY_FILE, ["demo"]).read_tools()}
    assert "demo_search_orders" in names
    assert not {"demo_create_orders", "demo_update_orders", "demo_create_customers"} & names


def test_invalid_registry_stops_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    raw["tools"][0]["binding"]["operation"] = "delete"  # not an allowed operation
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValidationError):
        load_registry(path, ["demo"])


def test_duplicate_tool_names_stop_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    raw["tools"].append(raw["tools"][0])
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="Duplicate"):
        load_registry(path, ["demo"])
