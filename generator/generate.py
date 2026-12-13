"""Command line entry point: reads the demo database and writes tools/registry.json.

Run by a developer after a schema change:
    uv run python -m generator.generate            # write tools/registry.json
    uv run python -m generator.generate --check    # exit 1 if the file is out of date

Steps: load generator/config.yaml -> read the schema (generator.sql_introspect) ->
build tools (generator.tool_builder) -> validate against generator/registry_schema.json
-> write. Output is byte-identical for the same schema, so git diffs show real changes only.
"""

import argparse
import json
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from generator.sql_introspect import engine_from_env, read_tables
from generator.tool_builder import build_registry

GENERATOR_DIR = Path(__file__).parent
CONFIG_FILE = GENERATOR_DIR / "config.yaml"
REGISTRY_SCHEMA_FILE = GENERATOR_DIR / "registry_schema.json"
REGISTRY_FILE = GENERATOR_DIR.parent / "tools" / "registry.json"


def load_config(path: Path = CONFIG_FILE) -> dict:
    with path.open(encoding="utf-8") as file:
        return yaml.safe_load(file)


def validate_registry(registry: dict) -> None:
    """Raise jsonschema.ValidationError if the registry does not match its schema."""
    schema = json.loads(REGISTRY_SCHEMA_FILE.read_text(encoding="utf-8"))
    Draft202012Validator(schema).validate(registry)


def registry_to_text(registry: dict) -> str:
    """Stable JSON text: fixed key order (as built), 2-space indent, trailing newline."""
    return json.dumps(registry, indent=2, ensure_ascii=False) + "\n"


def generate(config: dict) -> str:
    """Read the database named in the config and return the registry as JSON text."""
    engine = engine_from_env(config["database"])
    try:
        registry = build_registry(read_tables(engine), config)
    finally:
        engine.dispose()
    validate_registry(registry)
    return registry_to_text(registry)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=REGISTRY_FILE, help="where to write")
    parser.add_argument(
        "--check", action="store_true", help="don't write; exit 1 if --out is out of date"
    )
    args = parser.parse_args()

    text = generate(load_config())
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
