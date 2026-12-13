# 0004: Which columns a search tool can filter on

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 2

## Context

Every table gets a `search_<table>` tool. Its arguments are what an agent can filter on.
Too few filters and the agent can't answer simple questions ("unpaid invoices due before
November"). Too many and the tool gets confusing, slow queries become possible, and
personal data becomes a lookup key ("find the customer with Aadhaar X"). The build-kit
prompt says: filters on indexed and text columns, limit at most 50.

## Options considered

1. **Every column is a filter.** Simple, but it includes prices and totals that nobody
   searches by exact value, and personal data columns.
2. **Only indexed columns.** Every filter is fast, but names, cities and categories are
   not indexed here, and those are what people actually search by.
3. **Indexed or text columns (the build-kit rule), plus date ranges, minus personal
   data.** (chosen)

## Decision

`generator/tool_builder.py` (`search_filters`) applies these rules to each column, in order:

| Column | Becomes | Why |
|---|---|---|
| primary key | not a filter | `get_<table>_by_id` already covers it |
| listed in `pii_columns` (`generator/config.yaml`) | not a filter | no lookups by phone, email, PAN or Aadhaar |
| has a fixed list of values (from a `CHECK ... IN (...)`) | exact match, values listed as an `enum` | the agent sees the allowed statuses, so it can't invent one |
| other text | case-insensitive "contains" (`ILIKE '%' || :value || '%'`) | people type parts of names ("chamundi") |
| date | two arguments, `<col>_from` and `<col>_to` | dates are asked about as ranges ("last month"), never as one exact day |
| another indexed column (foreign keys) | exact match | "items of order 345" |
| any other number (prices, totals, stock) | not a filter | exact-value search on money is never what anyone wants |

Every search also has `limit` (default 20, maximum 50) and `offset`, and results are ordered by id.

Dates are an addition to the build-kit rule: without them, the common question "which
invoices are overdue?" can't be asked.

## Consequences

- Personal data stays out of search arguments. The values are still returned in rows;
  Phase 5 masks them.
- A misspelled column in `pii_columns` would quietly make it searchable, so the builder
  stops with a `ConfigError` when the config names a table or column that doesn't exist.
- Text "contains" searches on unindexed columns scan the table. That is fine at a few
  hundred rows. At real scale this needs trigram indexes, or limiting `contains` to
  indexed columns.
- No numeric ranges ("orders over ₹10,000"). Add `<col>_min`/`<col>_max` later if the
  Phase 6 evals show agents need them.
