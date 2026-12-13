# 0006: MCP SDK version, server API and HTTP transport

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 3

## Context

The gateway has to speak MCP over HTTP to clients like Claude Code. The MCP spec and
the Python SDK changed a lot in 2026. The installed SDK is **mcp 2.3.0**, a new major
version: `FastMCP` was renamed `MCPServer` (importing `mcp.server.fastmcp` raises an
error pointing to the migration guide), and the 2026-07-28 protocol revision added a
stateless, per-request mode. Most tutorials online still show 1.x code. Everything below
was checked against the installed package's README and source, not against old examples.

## Options considered

1. **`MCPServer` (high-level, decorator API).** `@mcp.tool()` turns a typed Python
   function into a tool and builds its JSON Schema from the type hints. That is great for
   hand-written tools, but ours are data: their names and schemas come from
   `tools/registry.json` at runtime. We would have to create Python functions on the fly,
   which is the "clever" metaprogramming CLAUDE.md rules out.
2. **Low-level `mcp.server.lowlevel.Server` with `on_list_tools` / `on_call_tool`
   handlers.** (chosen) Two plain async functions. `tools/list` returns the registry's
   own descriptions and schemas unchanged; `tools/call` hands the name and arguments to
   the pipeline.
3. **Write the JSON-RPC protocol ourselves.** Full control, but we'd re-implement the
   transport, version negotiation and session handling, and fall behind the spec.

Transport choices: Streamable HTTP is the HTTP transport in the current spec (the old
HTTP+SSE transport is legacy). Within it we chose `stateless_http=True` and
`json_response=True`.

## Decision

- `gateway/mcp_server.py` builds a low-level `Server("toolbridge", on_list_tools=...,
  on_call_tool=...)`. It is the only file that imports `mcp`.
- `gateway/main.py` mounts `server.streamable_http_app(stateless_http=True,
  json_response=True)` at `/` in FastAPI, so the endpoint is
  **`http://127.0.0.1:8000/mcp`**. A mounted app's lifespan does not run, so FastAPI's
  lifespan starts `server.session_manager.run()` itself.
- Stateless: each request carries everything it needs, so several gateway copies can run
  behind a load balancer without sticky sessions. JSON responses: our tools reply in one
  message, so we need no server-sent-event stream.
- Tool failures come back as `CallToolResult(is_error=True)` with a readable message, not
  as protocol errors, so the agent can read them and try again. Unexpected exceptions are
  logged; the agent sees no stack trace or SQL.
- The SDK turns on DNS-rebinding protection for a `127.0.0.1` host by default (allowed
  Host/Origin: localhost only). Phase 8 must set `transport_security` explicitly for the
  deployed hostname.

## Consequences

- Upgrading the SDK touches one file. `tests/gateway/test_mcp_integration.py` runs the
  real server under uvicorn and talks to it with the SDK's own `Client`, so an upgrade
  that breaks the wire format fails a test.
- We set tool annotations ourselves (`read_only_hint`). Write tools will be marked
  `read_only_hint=False` when Phase 4 serves them.
- Auth in Phase 4: the SDK offers OAuth resource-server hooks (`token_verifier`). For API
  keys we will check the `Authorization` header in FastAPI before the request reaches the
  MCP app, and keep the SDK's OAuth support for the later OAuth move.
