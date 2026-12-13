"""The FastAPI app: health check, the admin UI, and the MCP endpoint behind an API-key
gate. Started by:

    uv run uvicorn gateway.main:app --host 127.0.0.1 --port 8000

The MCP endpoint is served at  http://127.0.0.1:8000/mcp  (Streamable HTTP). Every
request to it needs `Authorization: Bearer <api key>` (keys: gateway/auth.py). The admin
UI is at  http://127.0.0.1:8000/admin  (gateway/admin, approvers only).

At startup it loads the registry, policy and users (a malformed file stops it), checks
every tool's table and columns exist, and refuses to start otherwise.
"""

import json
import logging
import time
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request

from gateway.admin import ADMIN_DIR, build_admin_router
from gateway.audit import AuditLog, AuditRecord
from gateway.auth import Authenticator
from gateway.mcp_server import build_mcp_server
from gateway.settings import Settings
from gateway.wiring import build_gateway


def host_check(public_host: str | None) -> TransportSecuritySettings:
    """The MCP SDK's DNS-rebinding protection: /mcp answers only requests whose Host (and
    Origin, when a browser sends one) is localhost or our own public hostname. The SDK
    enables this itself only for localhost, so a deployed gateway must name its host."""
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    if public_host:
        hosts.append(public_host)
        origins.append(f"https://{public_host}")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


ADMIN_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
)


class ApiKeyGate:
    """ASGI wrapper in front of the MCP app: step 1 of the pipeline (auth).

    No valid key -> HTTP 401 and one `unauthenticated` audit row; the request body is
    never read and the MCP app never runs. Valid key -> the `Caller` is stored on the
    request (`request.state.caller`) for the MCP handlers. The key itself goes no further.
    """

    def __init__(self, app, authenticator: Authenticator, audit: AuditLog):
        self.app = app
        self.authenticator = authenticator
        self.audit = audit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        request = Request(scope)
        caller = self.authenticator.authenticate(request.headers.get("authorization"))
        if caller is None:
            record = AuditRecord(None, None, None, None, decision="unauthenticated")
            record.status = "refused"
            record.latency_ms = round((time.perf_counter() - started) * 1000)
            await anyio.to_thread.run_sync(self.audit.write, record)
            await send_401(send)
            return

        scope.setdefault("state", {})["caller"] = caller
        await self.app(scope, receive, send)


async def send_401(send) -> None:
    body = json.dumps({"error": "A valid API key is required (Authorization: Bearer ...)."})
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b'Bearer realm="toolbridge"'),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body.encode()})


def show_gateway_logs() -> None:
    """Print the gateway's own INFO logs (e.g. PII masking time) next to uvicorn's.

    uvicorn sets up logging only for its own loggers, so without this our `gateway.*`
    messages would be dropped. Other libraries' loggers are left as they are.
    """
    gateway_logger = logging.getLogger("gateway")
    if not gateway_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        gateway_logger.addHandler(handler)
        gateway_logger.setLevel(logging.INFO)


def create_app(settings: Settings | None = None) -> FastAPI:
    show_gateway_logs()
    gateway = build_gateway(settings)
    mcp_server = build_mcp_server(gateway.pipeline)
    # Stateless: every request stands alone, so more gateway copies can run behind a
    # load balancer later. JSON responses: our tools answer in one message, no streaming.
    mcp_app = mcp_server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=host_check(gateway.settings.public_host),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        gateway.check_systems()
        # A mounted Starlette app's own lifespan does not run, so start the MCP
        # session manager here.
        async with mcp_server.session_manager.run():
            yield
        gateway.close()

    app = FastAPI(
        title="ToolBridge",
        version="0.8.0",
        lifespan=lifespan,
        # No interactive API docs: the only API is MCP, and /docs would load scripts
        # from a CDN.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def admin_security_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/admin"):
            # Only our own scripts and styles; no framing (clickjacking); forms post here.
            response.headers["Content-Security-Policy"] = ADMIN_CSP
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    def healthz() -> dict:
        # Public on purpose: says the gateway is up and how many tools it has, nothing more.
        return {"status": "ok", "tools": len(gateway.registry.tools)}

    @app.get("/favicon.ico")
    def favicon() -> Response:
        # Browsers ask for this on every admin page. Without this route the request would
        # reach the API-key gate and add an "unauthenticated" audit row that is not a
        # real access attempt. 204: there is no icon.
        return Response(status_code=204)

    app.include_router(build_admin_router(gateway))
    app.mount("/admin/static", StaticFiles(directory=ADMIN_DIR / "static"), name="admin-static")

    # Mounted last so the routes above win; the MCP app itself serves the /mcp path.
    app.mount("/", ApiKeyGate(mcp_app, gateway.authenticator, gateway.audit))
    return app


app = create_app()
