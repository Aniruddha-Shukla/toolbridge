"""Command line entry point: reads every customer system and writes tools/registry.json.

Run by a developer after a schema change:
    uv run python -m generator.generate            # write tools/registry.json
    uv run python -m generator.generate --check    # exit 1 if the file is out of date

Steps:
  1. the demo database: load generator/config.yaml -> read the schema
     (generator.sql_introspect) -> build demo_* tools (generator.tool_builder);
  2. each REST API in generator/openapi_systems.yaml (Phase 7): read its OpenAPI spec ->
     build its tools (generator.openapi_parser), e.g. erpnext_*;
  3. apply reviewed description overrides (generator/description_overrides.yaml, Phase 6)
     -> validate against generator/registry_schema.json -> write.
Output is byte-identical for the same schema and specs, so git diffs show real changes
only. Reading a spec needs no running system; only step 1 needs the database.
"""

import argparse
import json
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from generator import openapi_parser, tool_builder
from generator.sql_introspect import engine_from_env, read_tables

GENERATOR_DIR = Path(__file__).parent
REPO_ROOT = GENERATOR_DIR.parent
CONFIG_FILE = GENERATOR_DIR / "config.yaml"
OPENAPI_SYSTEMS_FILE = GENERATOR_DIR / "openapi_systems.yaml"
OVERRIDES_FILE = GENERATOR_DIR / "description_overrides.yaml"
REGISTRY_SCHEMA_FILE = GENERATOR_DIR / "registry_schema.json"
REGISTRY_FILE = REPO_ROOT / "tools" / "registry.json"


def load_config(path: Path = CONFIG_FILE) -> dict:
    with path.open(encoding="utf-8") as file:
        return yaml.safe_load(file)


def load_openapi_systems(path: Path = OPENAPI_SYSTEMS_FILE) -> list[dict]:
    """One config dict per REST API system, with its name under `system`, sorted by name."""
    raw = load_config(path) or {}
    return [{"system": name, **raw[name]} for name in sorted(raw)]


def load_spec(config: dict) -> dict:
    return load_config(REPO_ROOT / config["spec"])


def build_registry(
    postgres_tables: list, config: dict, openapi_systems: list[dict], specs: dict[str, dict]
) -> dict:
    """The whole registry: the demo database's tools first, then each API's, by system."""
    systems = {config["system"]: tool_builder.system_entry(config)}
    tools = tool_builder.build_tools(postgres_tables, config)
    for api in openapi_systems:
        if api["system"] in systems:
            raise ValueError(f"Two systems are called {api['system']}")
        spec = specs[api["system"]]
        systems[api["system"]] = openapi_parser.system_entry(spec, api)
        tools += openapi_parser.build_tools(spec, api)
    return {"registry_version": tool_builder.REGISTRY_VERSION, "systems": systems, "tools": tools}


def load_overrides(path: Path = OVERRIDES_FILE) -> dict[str, str]:
    """{tool name: description}. A missing file means no overrides."""
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or set(raw) != {"tools"} or not isinstance(raw["tools"], dict):
        raise ValueError(f"{path} must have exactly one key, `tools`, holding a mapping")
    for name, description in raw["tools"].items():
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"{path}: the description for {name} must be non-empty text")
    return raw["tools"]


def apply_overrides(registry: dict, overrides: dict[str, str]) -> None:
    """Replace descriptions only. Names, schemas and bindings are never touched."""
    tools = {tool["name"]: tool for tool in registry["tools"]}
    unknown = sorted(set(overrides) - set(tools))
    if unknown:
        raise ValueError(f"Description overrides for unknown tools: {unknown}")
    for name, description in overrides.items():
        tools[name]["description"] = description.strip()


def validate_registry(registry: dict) -> None:
    """Raise jsonschema.ValidationError if the registry does not match its schema."""
    schema = json.loads(REGISTRY_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(registry)


def registry_to_text(registry: dict) -> str:
    """Stable JSON text: fixed key order (as built), 2-space indent, trailing newline."""
    return json.dumps(registry, indent=2, ensure_ascii=False) + "\n"


def generate(config: dict, overrides: dict[str, str], openapi_systems: list[dict]) -> str:
    """Read the database and the API specs and return the registry as JSON text."""
    engine = engine_from_env(config["database"])
    try:
        tables = read_tables(engine)
    finally:
        engine.dispose()
    specs = {api["system"]: load_spec(api) for api in openapi_systems}
    registry = build_registry(tables, config, openapi_systems, specs)
    apply_overrides(registry, overrides)
    validate_registry(registry)
    return registry_to_text(registry)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=REGISTRY_FILE, help="where to write")
    parser.add_argument(
        "--check", action="store_true", help="don't write; exit 1 if --out is out of date"
    )
    args = parser.parse_args()

    text = generate(load_config(), load_overrides(), load_openapi_systems())
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if current != text:
            print(f"{args.out} is out of date. Run: uv run python -m generator.generate")
            return 1
        print(f"{args.out} is up to date.")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    tool_count = len(json.loads(text)["tools"])
    print(f"Wrote {tool_count} tools to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
