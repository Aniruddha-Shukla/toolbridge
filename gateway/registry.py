"""Loads tools/registry.json, checks it against its JSON Schema, and indexes tools by name.

Called by gateway.wiring at startup. A registry that fails validation stops the gateway
from starting: serving half-understood tools is worse than serving none.

The registry holds the tools of every customer system (demo, erpnext, ...). Only the
systems listed in TOOLBRIDGE_SYSTEMS are loaded, so the gateway can run without ERPNext.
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
    system: str  # which customer system runs it: a key of Registry.systems
    description: str
    write: bool
    input_schema: dict
    binding: dict


@dataclass(frozen=True)
class Registry:
    systems: dict[str, dict]  # name -> {"kind": "postgres", ...} for the loaded systems
    tools: dict[str, ToolDefinition]

    def read_tools(self) -> list[ToolDefinition]:
        """Tools that only read data, in registry order."""
        return [tool for tool in self.tools.values() if not tool.write]


def load_registry(path: Path, systems: list[str]) -> Registry:
    """Load the tools of the named systems. Asking for a system the registry does not
    have is an error, as is a tool whose name or connector does not match its system."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    schema = json.loads(REGISTRY_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(raw)

    unknown = sorted(set(systems) - set(raw["systems"]))
    if unknown:
        raise ValueError(f"TOOLBRIDGE_SYSTEMS names systems the registry does not have: {unknown}")

    tools = {}
    for entry in raw["tools"]:
        check_tool(entry, raw["systems"])
        if entry["system"] not in systems:
            continue
        if entry["name"] in tools:
            raise ValueError(f"Duplicate tool name in registry: {entry['name']}")
        tools[entry["name"]] = ToolDefinition(
            name=entry["name"],
            system=entry["system"],
            description=entry["description"],
            write=entry["write"],
            input_schema=entry["input_schema"],
            binding=entry["binding"],
        )
    loaded = {name: raw["systems"][name] for name in systems}
    return Registry(systems=loaded, tools=tools)


CONNECTOR_FOR_KIND = {"postgres": "postgres", "openapi": "http"}


def check_tool(entry: dict, systems: dict) -> None:
    """A tool must belong to a known system, carry its prefix, and use its connector."""
    system = systems.get(entry["system"])
    if system is None:
        raise ValueError(f"{entry['name']}: unknown system {entry['system']}")
    if not entry["name"].startswith(entry["system"] + "_"):
        raise ValueError(f"{entry['name']}: name must start with {entry['system']}_")
    if entry["binding"]["connector"] != CONNECTOR_FOR_KIND[system["kind"]]:
        raise ValueError(f"{entry['name']}: wrong connector for a {system['kind']} system")
