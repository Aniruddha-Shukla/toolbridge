"""Loads tools/registry.json, checks it against its JSON Schema, and indexes tools by name.

Called by gateway.main at startup. A registry that fails validation stops the gateway
from starting: serving half-understood tools is worse than serving none.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator

from gateway.settings import REPO_ROOT

REGISTRY_SCHEMA_FILE = REPO_ROOT / "generator" / "registry_schema.json"


@dataclass(frozen=True)
class ToolDefinition:
    """One tool from the registry: what the agent sees plus how the gateway runs it."""

    name: str
    description: str
    write: bool
    input_schema: dict
    binding: dict


@dataclass(frozen=True)
class Registry:
    database: str
    tools: dict[str, ToolDefinition]

    def read_tools(self) -> list[ToolDefinition]:
        """Tools that only read data, in registry order."""
        return [tool for tool in self.tools.values() if not tool.write]


def load_registry(path: Path) -> Registry:
    raw = json.loads(path.read_text(encoding="utf-8"))
    schema = json.loads(REGISTRY_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw)

    tools = {}
    for entry in raw["tools"]:
        if entry["name"] in tools:
            raise ValueError(f"Duplicate tool name in registry: {entry['name']}")
        tools[entry["name"]] = ToolDefinition(
            name=entry["name"],
            description=entry["description"],
            write=entry["write"],
            input_schema=entry["input_schema"],
            binding=entry["binding"],
        )
    return Registry(database=raw["source"]["database"], tools=tools)
