# 0005: Tool registry format, and committing the generated file

- **Date:** 2026-12-13
- **Status:** accepted; the format (version 1) is superseded by 0014 (version 2: several systems). Committing the generated file still holds.
- **Phase:** 2

## Context

The generator and the gateway need a shared format for tool definitions. The gateway
must turn a tool call into SQL safely, and a person must be able to review what an agent
will be able to do before it goes live.

## Options considered

1. **Store SQL text in each tool** (`"sql": "SELECT ... WHERE city ILIKE %s"`).
   Easy for the gateway, but the registry would become a place to inject SQL, and
   reviewing it means reading SQL strings.
2. **No registry: the gateway reads the schema at startup.** Always current, but there is
   nothing to review, and a schema change silently changes what agents can do.
3. **A JSON registry of tools, each with a structured `binding`** (table, operation,
   primary key, columns, filters), committed to git. (chosen)

## Decision

`tools/registry.json` holds `registry_version`, `source` (system, kind, database) and
`tools`. Each tool has what the agent sees (`name`, `description`, `input_schema`,
`write`) and a `binding` that the gateway uses. The binding holds **names only**:
`operation` is one of `get_by_id`, `search`, `create`, `update`, and each filter says
`exact`, `contains`, `from` or `to`. The gateway (Phase 3) builds SQL from fixed
templates, quotes identifiers, checks them against the live schema, and binds every value
as a parameter.

The format is defined in `generator/registry_schema.json` (JSON Schema 2020-12). The
generator validates its output against it before writing. The output is deterministic,
and the file is **committed**. `uv run python -m generator.generate --check`, run by a test,
fails when the file is out of date.

## Consequences

- Reviewing a schema change means reading a small JSON diff, e.g. one new filter.
- No SQL in the registry, so editing it can't inject SQL. Names are still checked
  against the database at startup, in case someone hand-edits it.
- Tool names follow the MCP spec's naming guidance (letters, digits, `_`, `-`, `.`, up to
  128 characters), enforced by the schema's `pattern`. Phase 3 re-checks this against the
  installed SDK.
- Phase 6 rewrites descriptions. Those must live in a separate overrides file, or the
  next `generate` would overwrite them.
- Phase 7 adds `kind: openapi` and an HTTP binding, which needs a `registry_version` bump
  or new `connector` options in the schema.
