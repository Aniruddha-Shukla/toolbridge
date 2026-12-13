# 0001: Why an MCP gateway

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 0 (planning)

## Context

Businesses want AI agents to answer questions and do work using their existing systems:
a database like the distributor's Postgres, or a REST API like ERPNext's. Agents reach
external systems through *tools*. MCP (Model Context Protocol) is the open standard most
agent clients, including Claude Code, use to discover and call tools.

Connecting an agent straight to a business system is risky:

- An agent can be wrong or be manipulated by text it reads (prompt injection), so it may
  call the wrong tool or pass harmful arguments.
- Results can contain personal data (phone numbers, Aadhaar, PAN) that should not be
  sent to a model provider or shown to every user.
- The business needs to know afterwards who did what, and to stop risky writes before
  they happen.
- Writing a custom tool server for each system by hand is slow and each one ends up with
  its own, slightly different security checks.

## Options considered

1. **Give the agent database credentials and a generic "run SQL" tool.**
   Quickest to build. But the agent can run any query, including writes and queries that
   leak every customer's data; there is no per-user policy, approval or masking; and SQL
   injection is the *intended* interface. Rejected.

2. **Hand-write one MCP server per target system.**
   Tools can be carefully designed. But every server must re-implement auth, policy,
   approvals, PII masking and audit, and the security checks drift apart. The work
   grows with every new system and every schema change.

3. **Use an existing vendor MCP server or a general API gateway.**
   Some databases and SaaS products ship their own MCP servers, and API gateways already
   do auth and rate limiting. But vendor servers each have their own security model (or
   little of one), and general API gateways do not understand tool calls, read/write
   intent, approvals, or PII inside results. Also, for a learning project, it would hide
   exactly the parts I want to understand and explain.

4. **Generate tools from the system's schema, and serve them all through one gateway
   that applies the same pipeline to every call.** (chosen)
   A generator turns a Postgres schema or OpenAPI spec into tool definitions. One
   gateway serves them over MCP and runs every call through auth -> policy ->
   approvals -> parameterised execution -> PII masking -> audit.

## Decision

Build option 4: a generator plus a single MCP gateway with a fixed, default-deny call
pipeline. The security checks live in one place, are tested once, and apply to every
target system. Adding a new system means writing a generator and a connector, not a new
security model.

MCP is the front door, but the pipeline does not depend on it: only
`gateway/mcp_server.py` imports the MCP SDK. If the spec changes again, or we ever want a
plain REST front door, the pipeline stays the same.

## Consequences

**Easier**
- One place to enforce and test auth, default-deny policy, approvals, PII masking and
  audit, so every target system gets the same protection.
- New tables or endpoints become tools by re-running the generator; the change shows up
  as a reviewable diff in `tools/registry.json`.
- Any MCP client (Claude Code and others) can use the tools without custom glue.
- Clear story for the project: each pipeline stage is a module that can be explained and
  measured on its own.

**Harder / given up**
- Every call takes an extra network hop and pipeline work. Phase 8 measures this overhead
  per stage; it must stay small compared with the query itself.
- The gateway holds service credentials for every target system, so it becomes a
  high-value target. It needs least-privilege DB roles, no token passthrough, secrets
  only from `.env`, and its own audit trail.
- Generated CRUD-style tools are less expressive than hand-designed ones, and generated
  descriptions may confuse agents. Phase 6 measures tool selection with evals and
  improves descriptions; hand-written "curated" tools may be added later if needed.
- We depend on the MCP spec and SDK, which are still changing. Keeping the SDK in one
  file limits the damage.

**Revisit**
- If evals show agents cannot pick the right generated tool reliably, consider fewer,
  higher-level tools (a later ADR).
- When OAuth replaces API keys, follow the MCP authorization spec of that time, and still
  never pass the caller's token through to the target system.
