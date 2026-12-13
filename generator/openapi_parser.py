"""Turns an OpenAPI 3.1 spec into tool definitions in the tools/registry.json format.

Called by generator.generate for every system in generator/openapi_systems.yaml. Pure
functions: the spec arrives as a dict, so the rules are easy to unit-test
(tests/generator/test_openapi_parser.py).

The rules (ADR 0013):
  - One tool per operation. Its name is `<system>_<operationId>`, so operationIds must be
    snake_case. Its description is the operation's `description` (or `summary`).
  - GET is a read. POST, PUT, PATCH and DELETE are writes, so they go through approvals.
  - The tool's arguments are the operation's path and query parameters plus the
    properties of a JSON request body, side by side. Two with the same name is an error.
  - A query parameter declared with `content: application/json` (instead of `schema`) is
    sent as JSON text; ERPNext's `filters` and `fields` work this way.
  - Only OpenAPI 3.1, whose schemas are plain JSON Schema, and only local `$ref`s
    (`#/components/...`). Anything else stops the generator with a clear error rather
    than producing a tool that half works.
"""

import re

HTTP_METHODS = ["get", "post", "put", "patch", "delete"]  # also the order tools are listed in
OPERATION_ID = re.compile(r"^[a-z][a-z0-9_]*$")


class SpecError(ValueError):
    """The spec uses something this parser does not support, or breaks one of its rules."""


def build_tools(spec: dict, config: dict) -> list[dict]:
    """All tools for one system, in path order, then method order (stable output)."""
    check_version(spec)
    tools = []
    for path in sorted(spec.get("paths", {})):
        path_item = spec["paths"][path]
        for method in HTTP_METHODS:
            if method in path_item:
                tools.append(operation_tool(spec, config, path, method))
    if not tools:
        raise SpecError("The spec has no operations")
    names = [tool["name"] for tool in tools]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise SpecError(f"operationIds used twice: {duplicates}")
    return tools


def system_entry(spec: dict, config: dict) -> dict:
    """What the registry's `systems` map says about this API."""
    return {"kind": "openapi", "spec": config["spec"], "api_version": spec["info"]["version"]}


def check_version(spec: dict) -> None:
    version = str(spec.get("openapi", ""))
    if not version.startswith("3.1"):
        raise SpecError(f"Only OpenAPI 3.1 is supported (this spec says {version or 'nothing'})")


# ---------------------------------------------------------------------------
# One operation -> one tool
# ---------------------------------------------------------------------------


def operation_tool(spec: dict, config: dict, path: str, method: str) -> dict:
    path_item = spec["paths"][path]
    operation = path_item[method]
    where = f"{method.upper()} {path}"

    operation_id = operation.get("operationId", "")
    if not OPERATION_ID.match(operation_id):
        raise SpecError(f"{where}: operationId must be snake_case, got {operation_id!r}")
    description = (operation.get("description") or operation.get("summary") or "").strip()
    if len(description) < 20:
        raise SpecError(f"{where}: needs a description an agent can choose by")

    properties: dict = {}
    required: list[str] = []
    params: list[dict] = []

    def add(name: str, schema: dict, is_required: bool, place: dict) -> None:
        if name in properties:
            raise SpecError(f"{where}: two arguments are called {name}")
        properties[name] = schema
        if is_required:
            required.append(name)
        params.append(place)

    # Parameters declared on the path apply to every operation under it.
    for raw in [*path_item.get("parameters", []), *operation.get("parameters", [])]:
        parameter = resolve(spec, raw)
        name, location = parameter["name"], parameter["in"]
        if location not in ("path", "query"):
            raise SpecError(f"{where}: {location} parameters are not supported ({name})")
        schema, is_json = parameter_schema(spec, parameter, where)
        place = {"name": name, "in": location}
        if is_json:
            place["json"] = True
        # Path parameters are always required (OpenAPI says so).
        add(name, schema, location == "path" or parameter.get("required", False), place)

    if "requestBody" in operation:
        body = request_body_schema(spec, operation["requestBody"], where)
        for name, schema in body.get("properties", {}).items():
            add(name, schema, name in body.get("required", []), {"name": name, "in": "body"})

    write = method != "get"
    input_schema = {"type": "object", "properties": properties}
    if required:
        input_schema["required"] = required
    if write and method in ("put", "patch"):
        # The path parameter(s) plus at least one field to change.
        input_schema["minProperties"] = len(required) + 1
    input_schema["additionalProperties"] = False

    binding = {
        "connector": "http",
        "method": method.upper(),
        "path": path,
        "params": params,
        "response_field": config.get("response_field"),
    }
    if write:
        # PUT, PATCH and DELETE act on an existing resource: if the same path has a GET,
        # the approval preview shows the resource as it is now. A POST creates something
        # new, so there is nothing to show (a GET on its path would be a list).
        acts_on_existing = method in ("put", "patch", "delete") and "get" in path_item
        binding["current_state_path"] = path if acts_on_existing else None

    return {
        "name": f"{config['system']}_{operation_id}",
        "system": config["system"],
        "description": description,
        "write": write,
        "input_schema": input_schema,
        "binding": binding,
    }


def parameter_schema(spec: dict, parameter: dict, where: str) -> tuple[dict, bool]:
    """The JSON Schema for a parameter, and whether it is sent as JSON text."""
    if "schema" in parameter:
        schema, is_json = parameter["schema"], False
    elif "content" in parameter:
        if list(parameter["content"]) != ["application/json"]:
            raise SpecError(f"{where}: {parameter['name']} must use application/json content")
        schema, is_json = parameter["content"]["application/json"]["schema"], True
    else:
        raise SpecError(f"{where}: {parameter['name']} has neither schema nor content")
    schema = inline_refs(spec, schema)
    if "description" in parameter and "description" not in schema:
        schema = {**schema, "description": parameter["description"]}
    return schema, is_json


def request_body_schema(spec: dict, request_body: dict, where: str) -> dict:
    body = resolve(spec, request_body)
    content = body.get("content", {})
    if list(content) != ["application/json"]:
        raise SpecError(f"{where}: only application/json request bodies are supported")
    schema = inline_refs(spec, content["application/json"]["schema"])
    if schema.get("type") != "object" or "properties" not in schema:
        raise SpecError(f"{where}: the request body must be an object with properties")
    return schema


# ---------------------------------------------------------------------------
# $ref handling: local references only, copied in place
# ---------------------------------------------------------------------------


def resolve(spec: dict, node: dict) -> dict:
    """Follow one `$ref` (and any chain of them) to the object it points at."""
    seen = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if ref in seen:
            raise SpecError(f"$ref loop at {ref}")
        seen.add(ref)
        if not ref.startswith("#/"):
            raise SpecError(f"Only local $refs are supported, got {ref}")
        node = spec
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")  # JSON Pointer escapes
            if not isinstance(node, dict) or part not in node:
                raise SpecError(f"$ref points at nothing: {ref}")
            node = node[part]
    return node


def inline_refs(spec: dict, schema, depth: int = 0):
    """A copy of `schema` with every `$ref` replaced by what it points at, so each tool's
    input_schema stands on its own (agents never see the spec's components)."""
    if depth > 20:
        raise SpecError("Schemas nest too deeply (a recursive $ref?)")
    if isinstance(schema, dict):
        target = resolve(spec, schema) if "$ref" in schema else schema
        siblings = {key: value for key, value in schema.items() if key != "$ref"}
        merged = {**target, **siblings} if "$ref" in schema else target
        return {key: inline_refs(spec, value, depth + 1) for key, value in merged.items()}
    if isinstance(schema, list):
        return [inline_refs(spec, item, depth + 1) for item in schema]
    return schema
