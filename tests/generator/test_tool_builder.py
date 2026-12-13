"""Tests for generator/tool_builder.py using hand-made tables, so no database is needed."""

import pytest
from jsonschema import Draft202012Validator

from generator.sql_introspect import ColumnInfo, TableInfo
from generator.tool_builder import ConfigError, build_registry, search_filters


def column(name, json_type="string", json_format=None, nullable=False, enum=None, identity=False):
    return ColumnInfo(
        name=name,
        json_type=json_type,
        json_format=json_format,
        nullable=nullable,
        has_default=identity,
        is_identity=identity,
        enum=enum,
    )


SHOPS = TableInfo(
    name="shops",
    primary_key="id",
    columns=(
        column("id", "integer", identity=True),
        column("name"),
        column("phone"),
        column("opened_on", json_format="date"),
        column("kind", enum=("retail", "wholesale")),
        column("region_id", "integer"),
        column("rating", "number"),
        column("notes", nullable=True),
    ),
    indexed_columns=frozenset({"id", "region_id", "phone"}),
)

CONFIG = {
    "system": "test",
    "database": "testdb",
    "write_tables": ["shops"],
    "pii_columns": {"shops": ["phone"]},
    "default_search_limit": 20,
    "max_search_limit": 50,
    "tables": {"shops": {"noun": "shop", "plural": "shops", "about": "test shops"}},
}


def tools_by_name(tables=(SHOPS,), config=CONFIG):
    return {tool["name"]: tool for tool in build_registry(list(tables), config)["tools"]}


def test_every_table_gets_get_by_id_and_search():
    read_only = {**CONFIG, "write_tables": []}
    assert set(tools_by_name(config=read_only)) == {"get_shops_by_id", "search_shops"}


def test_write_tables_also_get_create_and_update_marked_write():
    tools = tools_by_name()
    assert set(tools) == {"get_shops_by_id", "search_shops", "create_shops", "update_shops"}
    assert tools["create_shops"]["write"] and tools["update_shops"]["write"]
    assert not tools["get_shops_by_id"]["write"] and not tools["search_shops"]["write"]


def test_search_filter_rules():
    filters = {(f["param"], f["match"]) for f in search_filters(SHOPS, CONFIG)}
    assert filters == {
        ("name", "contains"),  # text
        ("opened_on_from", "from"),  # date -> range
        ("opened_on_to", "to"),
        ("kind", "exact"),  # enum
        ("region_id", "exact"),  # indexed, not text
        ("notes", "contains"),  # text, even if nullable
    }


def test_primary_key_pii_and_unindexed_numbers_are_never_filters():
    params = {f["param"] for f in search_filters(SHOPS, CONFIG)}
    assert "id" not in params  # get_by_id covers it
    assert "phone" not in params  # personal data, even though it is indexed
    assert "rating" not in params  # a number without an index


def test_search_limit_is_capped():
    limit = tools_by_name()["search_shops"]["input_schema"]["properties"]["limit"]
    assert limit["maximum"] == 50 and limit["minimum"] == 1


def test_every_input_schema_is_valid_and_closed():
    for tool in tools_by_name().values():
        Draft202012Validator.check_schema(tool["input_schema"])
        assert tool["input_schema"]["additionalProperties"] is False


def test_create_requires_non_nullable_columns_and_skips_identity():
    schema = tools_by_name()["create_shops"]["input_schema"]
    assert "id" not in schema["properties"]
    assert "notes" not in schema["required"]
    assert {"name", "phone", "kind", "region_id"} <= set(schema["required"])


def test_update_needs_id_and_at_least_one_field():
    validator = Draft202012Validator(tools_by_name()["update_shops"]["input_schema"])
    assert not validator.is_valid({"id": 3})
    assert not validator.is_valid({"name": "New name"})
    assert validator.is_valid({"id": 3, "name": "New name"})
    assert not validator.is_valid({"id": 3, "unknown_column": 1})


def test_enum_values_reach_the_input_schema():
    kind = tools_by_name()["search_shops"]["input_schema"]["properties"]["kind"]
    assert kind["enum"] == ["retail", "wholesale"]


def test_descriptions_say_when_to_use_and_writes_mention_approval():
    tools = tools_by_name()
    assert "if you don't know the id, use search_shops" in tools["get_shops_by_id"]["description"]
    assert "Example call: get_shops_by_id" in tools["get_shops_by_id"]["description"]
    for name in ("create_shops", "update_shops"):
        assert "approve" in tools[name]["description"]


def test_misspelled_pii_column_is_an_error():
    config = {**CONFIG, "pii_columns": {"shops": ["phon"]}}
    with pytest.raises(ConfigError, match="phon"):
        build_registry([SHOPS], config)


def test_unknown_write_table_is_an_error():
    with pytest.raises(ConfigError, match="nope"):
        build_registry([SHOPS], {**CONFIG, "write_tables": ["nope"]})


def test_tables_without_config_get_plain_descriptions():
    other = TableInfo("misc", "id", (column("id", "integer", identity=True),), frozenset({"id"}))
    bare_config = {**CONFIG, "write_tables": [], "pii_columns": {}, "tables": {}}
    tools = tools_by_name(tables=(other,), config=bare_config)
    assert "rows of misc" in tools["search_misc"]["description"]
