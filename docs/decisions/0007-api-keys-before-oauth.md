# 0007: API keys stored as hashes, OAuth later

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 4

## Context

From Phase 4 every request to `/mcp` must say who is calling, so policy can decide what
that caller's role may do. Callers are agent clients such as Claude Code, which can send a
fixed header (`claude mcp add ... --header "Authorization: Bearer <key>"`). The MCP spec's
own authorization method is OAuth 2.1, with the MCP server acting as a resource server,
and SDK 2.3 has hooks for it (`token_verifier`, ADR 0006). The build kit asks for API keys
mapped to users and roles in `config/users.yaml`.

## Options considered

1. **OAuth 2.1 with an authorization server.** The spec-native choice and right for a real
   product: short-lived tokens, a consent screen, revocation. But it needs an
   authorization server (Keycloak, Auth0, ...), and a lot of moving parts I could not yet
   explain line by line.
2. **API keys stored in plain text in `users.yaml`.** Simplest, but anyone who can read the
   repo or the server's disk has every key.
3. **API keys stored as SHA-256 hashes** (chosen). The key is shown once when created;
   the file holds only `sha256(key)`. A slow password hash (bcrypt, Argon2) is not needed:
   that exists to stop guessing of short human passwords, and our keys are 256 random
   bits (`secrets.token_urlsafe(32)`), so there is nothing to guess.

## Decision

Option 3, checked at the HTTP edge. `gateway/main.py` wraps the MCP app in a small ASGI
gate (`ApiKeyGate`): it reads `Authorization: Bearer <key>`, hashes the key and compares
it with every user's hash using `hmac.compare_digest`, without stopping at the first
match, so timing does not reveal anything. No valid key: HTTP 401 with
`WWW-Authenticate: Bearer`, one `unauthenticated` audit row, and the MCP app never runs.
A valid key: the `Caller(user, role)` is put on the request (`request.state.caller`), and
the MCP handlers read it from `ctx.request`. The key itself goes no further: it is not
logged, not stored, and never passed to a connector.

Keys are made with `uv run python -m gateway.auth new-key <user> --role <role>`. The
committed `config/users.yaml` holds three demo users' hashes; their raw keys live only in
the developer's git-ignored `.env`.

## Consequences

- Tests: wrong/missing key -> 401 plus an audit row; keys never appear in `users.yaml`,
  `audit_log` or `approvals`; connector methods take no headers or caller.
- No expiry or rotation schedule: a leaked key works until `new-key` replaces it.
  Acceptable for a local demo; Phase 8's public demo key must be a viewer key.
- `/healthz` stays public on purpose (it only says "ok" and the tool count).
- Moving to OAuth later changes only the gate (and SDK wiring in `mcp_server.py`): the
  pipeline already works with a `Caller`, not with keys.
