"""The admin UI (Phase 8): pending approvals with approve/reject, the audit log with
filters, the tools of every system, and the policy file, read-only.

Mounted at /admin by gateway.main. Server-rendered HTML (Jinja2 templates in
gateway/admin/templates/) with HTMX for the approve/reject buttons, so it stays in Python
and needs no build step (ADR 0016). It uses the same parts as the MCP side: the same
API keys (gateway.auth), the same policy, and gateway.approvals, so approving here is
exactly the same action as `python -m gateway.approvals approve`, audit row included.

Who may sign in: only roles in the policy's approver_roles (admin). Anyone else gets 403.
Sessions: signing in with an API key creates a random session token, kept in this
process's memory for 8 hours and sent back as an HttpOnly, SameSite=Strict cookie. Every
POST also needs the session's CSRF token. Restarting the gateway signs everyone out.
"""

import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

import anyio
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from gateway.approvals import ApprovalError
from gateway.audit import AuditRecord
from gateway.auth import Caller
from gateway.db import audit_log

ADMIN_DIR = Path(__file__).parent
SESSION_COOKIE = "toolbridge_admin"
SESSION_SECONDS = 8 * 60 * 60
AUDIT_PAGE_SIZE = 100
AUDIT_FILTERS = ["user_name", "tool", "decision", "status"]

templates = Jinja2Templates(directory=ADMIN_DIR / "templates")


@dataclass
class Session:
    caller: Caller
    csrf_token: str
    expires_at: float


@dataclass
class Sessions:
    """Signed-in admins, by random token. In memory: one gateway process (ADR 0016)."""

    by_token: dict[str, Session] = field(default_factory=dict)

    def create(self, caller: Caller) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)
        session = Session(caller, secrets.token_urlsafe(32), time.time() + SESSION_SECONDS)
        self.by_token[token] = session
        return token, session

    def get(self, token: str | None) -> Session | None:
        session = self.by_token.get(token or "")
        if session is None or session.expires_at < time.time():
            self.by_token.pop(token or "", None)
            return None
        return session

    def end(self, token: str | None) -> None:
        self.by_token.pop(token or "", None)


def build_admin_router(gateway) -> APIRouter:
    """The /admin pages for one gateway (gateway.wiring.Gateway)."""
    router = APIRouter(prefix="/admin")
    sessions = Sessions()

    def current(request: Request) -> Session | None:
        return sessions.get(request.cookies.get(SESSION_COOKIE))

    def page(request: Request, template: str, session: Session | None, **context) -> HTMLResponse:
        context.update(request=request, session=session)
        return templates.TemplateResponse(request, template, context)

    def to_login() -> RedirectResponse:
        return RedirectResponse("/admin/login", status_code=303)

    def check_csrf(session: Session, token: str) -> bool:
        return secrets.compare_digest(session.csrf_token, token)

    def shown(session: Session, value):
        """Personal data masked unless the role may see it (same rule as tool results)."""
        return gateway.pipeline.mask_for(session.caller, value, "admin")

    # --- signing in and out ------------------------------------------------------------

    @router.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        return page(request, "login.html", None, error=None)

    @router.post("/login")
    async def login(request: Request, api_key: str = Form("")):
        caller = gateway.authenticator.authenticate(f"Bearer {api_key.strip()}")
        if caller is None or not gateway.policy.can_approve(caller.role):
            record = AuditRecord(
                caller.user if caller else None,
                caller.role if caller else None,
                None,
                None,
                decision="denied" if caller else "unauthenticated",
            )
            record.status, record.error = "refused", "admin UI sign-in refused"
            await anyio.to_thread.run_sync(gateway.audit.write, record)
            error = "That key is not an approver's key." if caller else "Unknown API key."
            response = page(request, "login.html", None, error=error)
            response.status_code = 403 if caller else 401
            return response

        token, _ = sessions.create(caller)
        response = RedirectResponse("/admin/approvals", status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            path="/admin",
        )
        return response

    @router.post("/logout")
    def logout(request: Request, csrf_token: str = Form("")):
        session = current(request)
        if session and check_csrf(session, csrf_token):
            sessions.end(request.cookies.get(SESSION_COOKIE))
        response = to_login()
        response.delete_cookie(SESSION_COOKIE, path="/admin")
        return response

    @router.get("")
    def home():
        return RedirectResponse("/admin/approvals", status_code=303)

    # --- approvals -----------------------------------------------------------------------

    @router.get("/approvals", response_class=HTMLResponse)
    async def approvals_page(request: Request):
        session = current(request)
        if session is None:
            return to_login()
        pending = await anyio.to_thread.run_sync(gateway.approvals.list_pending)
        rows = [approval_view(session, row) for row in pending]
        return page(request, "approvals.html", session, approvals=rows)

    def approval_view(session: Session, row: dict) -> dict:
        return {
            "id": row["id"],
            "tool": row["tool"],
            "requested_by": f"{row['requested_by']} ({row['requested_role']})",
            "created_at": row["created_at"].strftime("%Y-%m-%d %H:%M"),
            "expires_at": row["expires_at"].strftime("%Y-%m-%d %H:%M"),
            "arguments": pretty(shown(session, row["arguments"])),
            "preview": pretty(shown(session, row["preview"])),
        }

    @router.post("/approvals/{approval_id}/{action}", response_class=HTMLResponse)
    async def decide(request: Request, approval_id: int, action: str, csrf_token: str = Form("")):
        session = current(request)
        if session is None:
            return Response("Signed out: reload the page and sign in again.", status_code=401)
        if not check_csrf(session, csrf_token) or action not in ("approve", "reject"):
            return Response("Refused: bad form token.", status_code=403)
        decide_now = gateway.approvals.approve if action == "approve" else gateway.approvals.reject
        try:
            outcome = await anyio.to_thread.run_sync(decide_now, session.caller, approval_id)
            message, ok = (
                f"Request {approval_id}: {outcome['status']}",
                outcome["status"] != "failed",
            )
            if outcome.get("error"):
                message += f" ({shown(session, outcome['error'])})"
        except ApprovalError as error:
            message, ok = str(shown(session, str(error))), False
        context = {"approval_id": approval_id, "message": message, "ok": ok}
        if request.headers.get("hx-request"):
            return page(request, "_decision.html", session, **context)
        return page(request, "decision.html", session, **context)

    # --- audit log -----------------------------------------------------------------------

    @router.get("/audit", response_class=HTMLResponse)
    async def audit_page(request: Request):
        session = current(request)
        if session is None:
            return to_login()
        filters = {
            name: request.query_params.get(name, "").strip()
            for name in AUDIT_FILTERS
            if request.query_params.get(name, "").strip()
        }
        rows = await anyio.to_thread.run_sync(read_audit, filters)
        for row in rows:
            row["arguments"] = pretty(row["arguments"]) if row["arguments"] is not None else ""
            row["occurred_at"] = row["occurred_at"].strftime("%Y-%m-%d %H:%M:%S")
        return page(request, "audit.html", session, rows=rows, filters=filters, names=AUDIT_FILTERS)

    def read_audit(filters: dict[str, str]) -> list[dict]:
        """Newest rows first. Filter values are bound parameters, never pasted into SQL.
        Audit arguments are already redacted when written, for every role."""
        query = select(audit_log).order_by(audit_log.c.id.desc()).limit(AUDIT_PAGE_SIZE)
        for name, value in filters.items():
            query = query.where(audit_log.c[name] == value)
        with gateway.gateway_engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    # --- tools and policy (read-only) ----------------------------------------------------

    @router.get("/tools", response_class=HTMLResponse)
    def tools_page(request: Request):
        session = current(request)
        if session is None:
            return to_login()
        roles = sorted({rule.role for rule in gateway.policy.rules})
        tools = [
            {
                "name": tool.name,
                "system": tool.system,
                "access": "write" if tool.write else "read",
                "roles": [
                    r
                    for r in roles
                    if gateway.policy.is_allowed(r, tool.name, "write" if tool.write else "read")
                ],
                "description": tool.description,
            }
            for tool in gateway.registry.tools.values()
        ]
        return page(request, "tools.html", session, tools=tools, systems=gateway.registry.systems)

    @router.get("/policy", response_class=HTMLResponse)
    def policy_page(request: Request):
        session = current(request)
        if session is None:
            return to_login()
        text = gateway.settings.policies_file.read_text(encoding="utf-8")
        return page(request, "policy.html", session, policy_text=text)

    return router


def pretty(value) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)
