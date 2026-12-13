"""The FastAPI app: health check plus the MCP endpoint. Started by uvicorn:

    uv run uvicorn gateway.main:app --host 127.0.0.1 --port 8000

The MCP endpoint is served at  http://127.0.0.1:8000/mcp  (Streamable HTTP).

At startup it loads tools/registry.json, reads the target database's schema, and refuses
to start if any tool refers to a table or column that does not exist.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from connectors.postgres import PostgresConnector
from gateway.mcp_server import build_mcp_server
from gateway.pipeline import Pipeline
from gateway.registry import load_registry
from gateway.settings import Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    registry = load_registry(settings.registry_file)
    connector = PostgresConnector.connect(
        settings.postgres_host,
        settings.postgres_port,
        settings.reader_user,
        settings.reader_password,
        registry.database,
    )
    pipeline = Pipeline(registry=registry, connector=connector)
    mcp_server = build_mcp_server(pipeline)
    # Stateless: every request stands alone, so more gateway copies can run behind a
    # load balancer later. JSON responses: our tools answer in one message, no streaming.
    mcp_app = mcp_server.streamable_http_app(stateless_http=True, json_response=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        connector.load_schema()
        connector.check_bindings([tool.binding for tool in registry.tools.values()])
        # A mounted Starlette app's own lifespan does not run, so start the MCP
        # session manager here.
        async with mcp_server.session_manager.run():
            yield
        connector.engine.dispose()

    app = FastAPI(title="ToolBridge", version="0.3.0", lifespan=lifespan)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "tools": len(pipeline.visible_tools())}

    # Mounted last so /healthz above wins; the MCP app itself serves the /mcp path.
    app.mount("/", mcp_app)
    return app


app = create_app()
