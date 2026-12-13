"""Turns TableInfo objects into tool definitions in the tools/registry.json format.

Called by generator.generate. Pure functions only: no database, no files, so every rule
here (which tools exist, which columns are searchable, what descriptions say) is easy
to unit-test. The rules for searchable columns are explained in
docs/decisions/0004-searchable-columns.md.
"""

import json

from generator.sql_introspect import ColumnInfo, TableInfo

REGISTRY_VERSION = 2


class ConfigError(ValueError):
    """generator/config.yaml names a table or column that does not exist."""


def build_tools(tables: list[TableInfo], config: dict) -> list[dict]:
    """Every table's tools, in a stable order. Names start with the system, e.g. demo_."""
    check_config(tables, config)
    tools = []
    for table in tables:  # already sorted by name
        tools.append(get_by_id_tool(table, config))
        tools.append(search_tool(table, config))
        if table.name in config["write_tables"]:
            tools.append(create_tool(table, config))
            tools.append(update_tool(table, config))
    return tools


def system_entry(config: dict) -> dict:
    """What the registry's `systems` map says about this database."""
    return {"kind": "postgres", "database": config["database"]}


def check_config(tables: list[TableInfo], config: dict) -> None:
    """Stop if the config refers to something missing. A typo in pii_columns would
    otherwise make a personal-data column searchable without anyone noticing."""
    by_name = {table.name: table for table in tables}
    for table_name in config["write_tables"]:
        if table_name not in by_name:
            raise ConfigError(f"write_tables: no table called {table_name}")
    for table_name, column_names in config.get("pii_columns", {}).items():
        if table_name not in by_name:
            raise ConfigError(f"pii_columns: no table called {table_name}")
        known = {column.name for column in by_name[table_name].columns}
        for column_name in column_names:
            if column_name not in known:
                raise ConfigError(f"pii_columns: {table_name} has no column {column_name}")
    for table_name in config.get("tables", {}):
        if table_name not in by_name:
            raise ConfigError(f"tables: no table called {table_name}")


# ---------------------------------------------------------------------------
# Which columns can be searched, and how (ADR 0004)
# ---------------------------------------------------------------------------


def search_filters(table: TableInfo, config: dict) -> list[dict]:
    """Return the search filters for a table, in column order.

    A column is searchable if it is not the primary key (get_by_id covers that), not
    personal data, and is either indexed, text, or a date:
      - a column with a fixed list of values (enum) -> exact match
      - other text                                  -> case-insensitive "contains"
      - a date                                      -> a from/to range (two arguments)
      - another indexed column (e.g. a foreign key) -> exact match
    Numbers that are not indexed (prices, totals) are not searchable.
    """
    pii = set(config.get("pii_columns", {}).get(table.name, []))
    filters = []
    for column in table.columns:
        if column.name == table.primary_key or column.name in pii:
            continue
        if column.enum:
            filters.append({"param": column.name, "column": column.name, "match": "exact"})
        elif column.json_type == "string" and column.json_format is None:
            filters.append({"param": column.name, "column": column.name, "match": "contains"})
        elif column.json_format in ("date", "date-time"):
            filters.append({"param": f"{column.name}_from", "column": column.name, "match": "from"})
            filters.append({"param": f"{column.name}_to", "column": column.name, "match": "to"})
        elif column.name in table.indexed_columns:
            filters.append({"param": column.name, "column": column.name, "match": "exact"})
    return filters


# ---------------------------------------------------------------------------
# One function per kind of tool
# ---------------------------------------------------------------------------


def get_by_id_tool(table: TableInfo, config: dict) -> dict:
    words = table_words(table, config)
    name = tool_name(config, f"get_{table.name}_by_id")
    search_name = tool_name(config, f"search_{table.name}")
    description = (
        f"Get one {words['noun']} by its id. Returns every column: {column_list(table)}. "
        f"Use this when you already know the {words['noun']}'s id, for example from a "
        f"{search_name} result; if you don't know the id, use {search_name}. "
        f"Example call: {example_call(name, {table.primary_key: 42})}"
    )
    return {
        "name": name,
        "system": config["system"],
        "description": description,
        "write": False,
        "input_schema": {
            "type": "object",
            "properties": {
                table.primary_key: {
                    "type": "integer",
                    "minimum": 1,
                    "description": f"The {words['noun']}'s id.",
                }
            },
            "required": [table.primary_key],
            "additionalProperties": False,
        },
        "binding": binding(table, "get_by_id", all_column_names(table)),
    }


def search_tool(table: TableInfo, config: dict) -> dict:
    words = table_words(table, config)
    name = tool_name(config, f"search_{table.name}")
    filters = search_filters(table, config)
    default_limit = config["default_search_limit"]
    max_limit = config["max_search_limit"]

    properties = {}
    for search_filter in filters:
        column = table.column(search_filter["column"])
        properties[search_filter["param"]] = filter_schema(column, search_filter["match"])
    properties["limit"] = {
        "type": "integer",
        "minimum": 1,
        "maximum": max_limit,
        "default": default_limit,
        "description": f"Most rows to return (default {default_limit}, at most {max_limit}).",
    }
    properties["offset"] = {
        "type": "integer",
        "minimum": 0,
        "default": 0,
        "description": "Rows to skip, for the next page of results.",
    }

    filter_names = ", ".join(search_filter["param"] for search_filter in filters) or "none"
    description = (
        f"Search {words['about']}. Returns up to `limit` {words['plural']} (default "
        f"{default_limit}, at most {max_limit}), ordered by id, each with: "
        f"{column_list(table)}. Use this to find {words['plural']} when you don't know the "
        f"id. Every filter is optional and they are combined with AND; text filters are "
        f"case-insensitive partial matches. Filters: {filter_names}."
    )
    if "example_search" in words:
        description += f" Example call: {example_call(name, words['example_search'])}"

    tool_binding = binding(table, "search", all_column_names(table))
    tool_binding["filters"] = filters
    tool_binding["max_limit"] = max_limit
    return {
        "name": name,
        "system": config["system"],
        "description": description,
        "write": False,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        },
        "binding": tool_binding,
    }


def create_tool(table: TableInfo, config: dict) -> dict:
    words = table_words(table, config)
    name = tool_name(config, f"create_{table.name}")
    columns = writable_columns(table)
    required = [c.name for c in columns if not c.nullable and not c.has_default]
    description = (
        f"Create a new {words['noun']} ({words['about']}). This is a write: it does not "
        f"run straight away. The gateway saves it as a pending request with a preview, and "
        f"a person must approve it first. Required fields: {', '.join(required)}."
    )
    if "example_create" in words:
        description += f" Example call: {example_call(name, words['example_create'])}"
    return {
        "name": name,
        "system": config["system"],
        "description": description,
        "write": True,
        "input_schema": {
            "type": "object",
            "properties": {column.name: value_schema(column) for column in columns},
            "required": required,
            "additionalProperties": False,
        },
        "binding": binding(table, "create", [column.name for column in columns]),
    }


def update_tool(table: TableInfo, config: dict) -> dict:
    words = table_words(table, config)
    name = tool_name(config, f"update_{table.name}")
    columns = writable_columns(table)
    properties = {
        table.primary_key: {
            "type": "integer",
            "minimum": 1,
            "description": f"The id of the {words['noun']} to change.",
        }
    }
    properties.update({column.name: value_schema(column) for column in columns})
    description = (
        f"Change fields of one existing {words['noun']}, found by its id. Only the fields "
        f"you pass are changed. This is a write: it does not run straight away. The gateway "
        f"saves it as a pending request with a preview of the row before and after, and a "
        f"person must approve it first."
    )
    if "example_update" in words:
        description += f" Example call: {example_call(name, words['example_update'])}"
    return {
        "name": name,
        "system": config["system"],
        "description": description,
        "write": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": [table.primary_key],
            # The id plus at least one field to change.
            "minProperties": 2,
            "additionalProperties": False,
        },
        "binding": binding(table, "update", [column.name for column in columns]),
    }


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def tool_name(config: dict, action: str) -> str:
    """Tool names start with the system name, so tools from two systems never clash."""
    return f"{config['system']}_{action}"


def binding(table: TableInfo, operation: str, columns: list[str]) -> dict:
    return {
        "connector": "postgres",
        "table": table.name,
        "operation": operation,
        "primary_key": table.primary_key,
        "columns": columns,
    }


def table_words(table: TableInfo, config: dict) -> dict:
    """Nouns and examples from config.yaml, with plain fallbacks for unknown tables."""
    words = {"noun": table.name, "plural": table.name, "about": f"rows of {table.name}"}
    words.update(config.get("tables", {}).get(table.name, {}))
    return words


def all_column_names(table: TableInfo) -> list[str]:
    return [column.name for column in table.columns]


def column_list(table: TableInfo) -> str:
    return ", ".join(all_column_names(table))


def writable_columns(table: TableInfo) -> list[ColumnInfo]:
    """Columns a create/update may set: everything except database-generated ids."""
    return [column for column in table.columns if not column.is_identity]


def value_schema(column: ColumnInfo) -> dict:
    """JSON Schema for one column's value, as used by create/update arguments."""
    schema: dict = {"type": [column.json_type, "null"] if column.nullable else column.json_type}
    if column.json_format:
        schema["format"] = column.json_format
    if column.enum:
        schema["enum"] = list(column.enum)
    schema["description"] = column.name.replace("_", " ").capitalize() + "."
    return schema


def filter_schema(column: ColumnInfo, match: str) -> dict:
    """JSON Schema for one search argument."""
    readable = column.name.replace("_", " ")
    schema: dict = {"type": column.json_type}
    if column.json_format:
        schema["format"] = column.json_format
    if column.enum:
        schema["enum"] = list(column.enum)
    descriptions = {
        "exact": f"Only rows whose {readable} is exactly this.",
        "contains": f"Only rows whose {readable} contains this text (any case).",
        "from": f"Only rows with {readable} on or after this date (YYYY-MM-DD).",
        "to": f"Only rows with {readable} on or before this date (YYYY-MM-DD).",
    }
    schema["description"] = descriptions[match]
    return schema


def example_call(tool_name: str, arguments: dict) -> str:
    return f"{tool_name}({json.dumps(arguments, ensure_ascii=False)})"
