# 0014: One registry for several systems, and the HTTP connector

- **Date:** 2026-12-13
- **Status:** accepted (supersedes the registry format of 0005)
- **Phase:** 7

## Context

Until Phase 6 the gateway served one Postgres database. Phase 7 must serve the demo
database and ERPNext from one gateway, with tool names prefixed by system, and with all
Phase 4 guardrails (default-deny policy, approvals for writes, no credential passthrough,
audit) applying to both, ideally without touching the pipeline.

## Options considered

1. **One registry file per system**, loaded side by side. Pros: each regenerates alone.
   Cons: renames `tools/registry.json` everywhere; duplicate names across files are only
   caught at load time.
2. **One registry with a `systems` map** and a `system` field on each tool. Pros: one file
   to review and validate; the generator checks names are unique across systems. Cons:
   regenerating needs the demo database even when only the ERPNext spec changed.
3. Prefix style: `demo.search_orders` versus `demo_search_orders`. Dots are allowed by MCP
   but some clients and LLM function-calling APIs reject them.

## Decision

Option 2 with underscores (chosen by the user): registry format 2 has
`systems: {demo: {kind: postgres, ...}, erpnext: {kind: openapi, ...}}`, and each tool
has `system` and a name starting `<system>_`. The loader refuses a tool without its prefix
or with the wrong connector for its system. `TOOLBRIDGE_SYSTEMS` (default `demo`) says
which systems a gateway serves, so it runs without ERPNext.

Connectors share one small interface (`connectors/base.py`: `start`, `run_read`,
`preview_write`, `run_write`, `current_user`, `close`). The gateway keeps **two connectors
per system**, as for Postgres since Phase 4: a reader for reads and write previews, and a
writer used only for approved writes. The pipeline and approvals pick them by the tool's
system: `self.readers[tool.system]`. That one-line lookup is the only change to the
guardrail code; policy, approval, masking and audit steps are unchanged.

`connectors/http.py` (the HTTP connector):

- builds each request only from the binding's method, path and listed parameters;
  path values are percent-encoded with `safe=""`, so `../User` cannot leave its segment;
- sends only the gateway's own `Authorization` header, fixed when the connector is built;
  its methods take `(binding, arguments)` only, so request headers cannot reach it;
- ignores proxy and .netrc settings from the environment (`trust_env=False`) and does not
  follow redirects;
- previews a PUT/PATCH/DELETE by GETting the resource as it is now (reader key only);
  a POST preview sends nothing;
- turns a 404 into `NoSuchRow`, and other errors into a short message without ERPNext's
  Python traceback.

## Consequences

- Tool names changed (`search_orders` -> `demo_search_orders`); policies, description
  overrides and eval tasks were renamed. The Phase 6 eval results were measured with the
  old names.
- A new REST system needs a spec, an entry in `generator/openapi_systems.yaml`, its
  service accounts in `.env`, and a few lines in `gateway.wiring.build_connectors`.
- The no-passthrough test for HTTP inspects every outgoing request's headers through a
  fake transport (`tests/connectors/test_http.py`).
