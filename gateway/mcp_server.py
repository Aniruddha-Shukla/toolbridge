"""Exposes the pipeline as an MCP server. Called by gateway.main, which serves it over HTTP.

This is the only file that imports the MCP SDK (mcp 2.3, see ADR 0006). It uses the
SDK's low-level `Server`, because our tools come from tools/registry.json at runtime;
the decorator-style `MCPServer` builds schemas from Python function signatures instead.

Who is calling: the API-key gate in gateway.main checks the key before a request gets
here and puts the `Caller` on the HTTP request (`request.state.caller`). The SDK hands
that HTTP request to our handlers as `ctx.request`.

Two handlers:
  - tools/list -> only the tools this caller's role may call
  - tools/call -> pipeline.run_call(), result as JSON text plus structured content
"""

import json
import logging

import anyio
from mcp import types
from mcp.server.lowlevel import Server

from gateway.auth import Caller
from gateway.pipeline import Pipeline, ToolCallError

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "ToolBridge serves tools over a small Mysuru wholesale distributor's systems. Tool names "
    "start with the system: demo_* tools use its database (customers, products, orders, order "
    "items, invoices); erpnext_* tools, when enabled, use its ERPNext (customers, items, "
    "sales orders). Use demo_search_* or erpnext_list_* to find records, then the get tool "
    "for one record. create/update tools never change data directly: they "
    "return a pending approval with a preview, which an admin must approve. "
    "Personal data is masked for most roles and keeps only a hint, e.g. Aadhaar "
    "'XXXX XXXX 8901', phone '+91XXXXXX5678': you cannot search by these values. "
    "All data is fake demo data."
)


def caller_of(ctx) -> Caller | None:
    """The caller the API-key gate attached to this HTTP request, if any."""
    request = getattr(ctx, "request", None)
    if request is None:
        return None
    return getattr(request.state, "caller", None)


def build_mcp_server(pipeline: Pipeline) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        caller = caller_of(ctx)
        visible = pipeline.visible_tools(caller) if caller else []
        tools = [
            types.Tool(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
                annotations=types.ToolAnnotations(read_only_hint=not tool.write),
            )
            for tool in visible
        ]
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        caller = caller_of(ctx)
        if caller is None:
            # Cannot normally happen: the gate answers 401 first. Refuse rather than guess.
            return error_result("Not authenticated.")
        arguments = params.arguments or {}
        try:
            # Database calls block, so run them off the event loop.
            result = await anyio.to_thread.run_sync(
                pipeline.run_call, caller, params.name, arguments
            )
        except ToolCallError as error:
            return error_result(str(error))
        except Exception:
            # Don't leak stack traces or SQL to the agent; log them for the developer.
            logger.exception("Tool %s failed", params.name)
            return error_result(f"{params.name} failed inside the gateway. Try again later.")

        text = json.dumps(result, ensure_ascii=False)
        return types.CallToolResult(
            content=[types.TextContent(text=text)], structured_content=result
        )

    return Server(
        "toolbridge",
        version="0.7.0",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def error_result(message: str) -> types.CallToolResult:
    """Tool errors are returned as results (is_error=True) so the agent can read them."""
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)
