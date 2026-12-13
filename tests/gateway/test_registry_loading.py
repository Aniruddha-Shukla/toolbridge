"""Tests for gateway/registry.py: loading and validating tools/registry.json."""

import json

import pytest
from jsonschema import ValidationError

from gateway.registry import load_registry
from gateway.settings import DEFAULT_REGISTRY_FILE


def test_loads_the_committed_registry():
    registry = load_registry(DEFAULT_REGISTRY_FILE)
    assert registry.database == "customer_demo"
    assert "search_customers" in registry.tools


def test_read_tools_excludes_writes():
    names = {tool.name for tool in load_registry(DEFAULT_REGISTRY_FILE).read_tools()}
    assert "search_orders" in names
    assert not {"create_orders", "update_orders", "create_customers"} & names


def test_invalid_registry_stops_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    raw["tools"][0]["binding"]["operation"] = "delete"  # not an allowed operation
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValidationError):
        load_registry(path)


def test_duplicate_tool_names_stop_loading(tmp_path):
    raw = json.loads(DEFAULT_REGISTRY_FILE.read_text())
    raw["tools"].append(raw["tools"][0])
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="Duplicate"):
        load_registry(path)
