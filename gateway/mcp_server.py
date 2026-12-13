"""Exposes the pipeline as an MCP server. Called by gateway.main, which serves it over HTTP.

This is the only file that imports the MCP SDK (mcp 2.3, see ADR 0006). It uses the
SDK's low-level `Server`, because our tools come from tools/registry.json at runtime;
the decorator-style `MCPServer` builds schemas from Python function signatures instead.

Two handlers:
  - tools/list -> the pipeline's visible tools, with their registry descriptions/schemas
  - tools/call -> pipeline.run_call(), result as JSON text plus structured content
"""

import json
import logging

import anyio
from mcp import types
from mcp.server.lowlevel import Server

from gateway.pipeline import Pipeline, ToolCallError

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "ToolBridge serves read-only tools over a small Mysuru wholesale distributor's "
    "database (customers, products, orders, order items, invoices). Use search_* tools to "
    "find rows, then get_*_by_id for one row. All data is fake demo data."
)


def build_mcp_server(pipeline: Pipeline) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        tools = [
            types.Tool(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
                annotations=types.ToolAnnotations(read_only_hint=not tool.write),
            )
            for tool in pipeline.visible_tools()
        ]
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        arguments = params.arguments or {}
        try:
            # The connector uses blocking database calls, so run them off the event loop.
            rows = await anyio.to_thread.run_sync(pipeline.run_call, params.name, arguments)
        except ToolCallError as error:
            return error_result(str(error))
        except Exception:
            # Don't leak stack traces or SQL to the agent; log them for the developer.
            logger.exception("Tool %s failed", params.name)
            return error_result(f"{params.name} failed inside the gateway. Try again later.")

        result = {"row_count": len(rows), "rows": rows}
        text = json.dumps(result, ensure_ascii=False)
        return types.CallToolResult(
            content=[types.TextContent(text=text)], structured_content=result
        )

    return Server(
        "toolbridge",
        version="0.3.0",
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def error_result(message: str) -> types.CallToolResult:
    """Tool errors are returned as results (is_error=True) so the agent can read them."""
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)
