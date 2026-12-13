"""The path every tool call takes through the gateway. Called by gateway.mcp_server.

This file knows nothing about MCP: it takes a tool name and arguments and returns rows,
so it can be tested directly. The full pipeline (docs/ARCHITECTURE.md) is:

    1 auth -> 2 policy -> 3 approvals (writes) -> 4 execute -> 5 PII masking -> 6 audit

Phase 3 runs step 4 only, for read tools. Auth, policy, approvals and audit arrive in
Phase 4, PII masking in Phase 5. Until then the gateway listens on 127.0.0.1 only.
"""

from dataclasses import dataclass

from jsonschema import Draft202012Validator, FormatChecker

from connectors.postgres import PostgresConnector
from gateway.registry import Registry, ToolDefinition


class ToolCallError(Exception):
    """A call the gateway refuses or cannot run. The message is safe to show the agent."""


@dataclass
class Pipeline:
    registry: Registry
    connector: PostgresConnector

    def visible_tools(self) -> list[ToolDefinition]:
        """Tools an agent may see. Phase 3: read tools only."""
        return self.registry.read_tools()

    def run_call(self, tool_name: str, arguments: dict) -> list[dict]:
        tool = self.registry.tools.get(tool_name)
        if tool is None:
            raise ToolCallError(f"Unknown tool: {tool_name}")
        if tool.write:
            # Write tools only ever run through an approval (Phase 4). Until that
            # exists, they are not served at all.
            raise ToolCallError(f"{tool_name} changes data and is not enabled yet.")

        check_arguments(tool, arguments)
        arguments = with_defaults(tool, arguments)
        return self.connector.run_read(tool.binding, arguments)


def check_arguments(tool: ToolDefinition, arguments: dict) -> None:
    """Validate arguments against the tool's JSON Schema, including date formats."""
    validator = Draft202012Validator(tool.input_schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(arguments), key=lambda error: list(error.path))
    if errors:
        problems = "; ".join(describe_error(error) for error in errors)
        raise ToolCallError(f"Invalid arguments for {tool.name}: {problems}")


def describe_error(error) -> str:
    where = ".".join(str(part) for part in error.path)
    return f"{where}: {error.message}" if where else error.message


def with_defaults(tool: ToolDefinition, arguments: dict) -> dict:
    """Fill in schema defaults (limit, offset) the agent left out."""
    filled = dict(arguments)
    for name, schema in tool.input_schema["properties"].items():
        if name not in filled and "default" in schema:
            filled[name] = schema["default"]
    return filled
