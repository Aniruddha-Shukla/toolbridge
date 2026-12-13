# 0016: Admin UI with FastAPI, Jinja2 templates and HTMX

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 8

## Context

Phase 8 needs a minimal admin UI: pending approvals with approve/reject, the audit log with
filters, the tools, and the policy (read-only). Approvers sign in with the same API keys as
the MCP side. It must reuse `gateway.approvals` so approving in the browser is exactly the
same action as the CLI (same checks, same audit row), and the author must be able to
explain all of it. It is four pages, used by one or two people.

## Options considered

1. **Next.js (React) front end + a JSON API in the gateway.** Pros: the common stack for
   web UIs, rich components. Cons: a second language, toolchain and build step; a new
   JSON API surface that needs its own auth, CORS and CSRF handling; a separate deploy or a
   static export. Most of the code would be plumbing between two apps.
2. **FastAPI + server-rendered Jinja2 templates + HTMX.** Pages are rendered by the same
   app that holds the approvals and audit code; HTMX (one 50 KB script) lets the
   approve/reject buttons replace their card without a page reload. Pros: one process,
   one language, no build step, every route is a short Python function calling existing
   code. Cons: less interactive; templates are less structured than components.
3. **No UI, CLI only.** Pros: nothing new. Cons: fails the phase requirement.

## Decision

Option 2. `gateway/admin/` is an APIRouter mounted at `/admin` by `gateway.main`, with
templates in `gateway/admin/templates/` and HTMX 2.0.11 vendored in `gateway/admin/static/`
(checked against npm's published sha512, served by the gateway so no third-party script
loads).

Security choices:

- Only roles in the policy's `approver_roles` may sign in (403 otherwise, audited).
- Signing in creates a random session token held in memory (8 hours) and sent as an
  `HttpOnly`, `SameSite=Strict` cookie scoped to `/admin`, `Secure` over HTTPS. The API key
  itself is never stored in the cookie.
- Every POST carries the session's CSRF token, compared in constant time.
- `/admin` responses send a strict Content-Security-Policy (`script-src 'self'`, no inline
  scripts or styles, `frame-ancestors 'none'`), `nosniff`, `no-referrer` and `no-store`.
- Audit filters are bound parameters; approval previews are masked with the same rule as
  tool results.

## Consequences

- The UI is about 250 lines of Python and eight small templates; tests drive it through
  FastAPI's TestClient (`tests/gateway/test_admin_ui.py`), including an end-to-end
  approve, a non-approver's 403 and the CSRF check.
- In-memory sessions mean one gateway process: a restart signs approvers out, and running
  several copies would need a shared session store (or signed cookies). Acceptable for a
  demo; noted in the README's limitations.
- Jinja2 and python-multipart became direct dependencies (they were only transitive).
- The interactive API docs (`/docs`) are turned off: the only API is MCP, and the docs
  page would load scripts from a CDN.
