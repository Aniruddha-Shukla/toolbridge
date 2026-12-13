"""Runs tools against a REST API described by an OpenAPI spec (ERPNext, from Phase 7).

Implements connectors.base.Connector. Called by gateway.pipeline (reads, and previews of
writes) and gateway.approvals (approved writes), for tools whose system has
`kind: openapi` in tools/registry.json. Built by gateway.wiring, twice per system: once
with the read-only service key and once with the write service key (ADR 0014).

What it sends, and nothing else:
  - the method and path from the tool's binding; path values are percent-encoded, so an
    argument like "../User" stays inside its path segment;
  - query parameters and a JSON body built only from the arguments the binding lists;
  - the gateway's own `Authorization` header, fixed when the connector is built. The
    caller's API key and request headers never reach this file.
The client ignores proxy settings and .netrc files from the environment
(`trust_env=False`) and does not follow redirects, so a request goes only to the
configured base URL, with only this header.
"""

import json
from urllib.parse import quote

import httpx

from connectors.base import BindingError, NoSuchRow

TIMEOUT_SECONDS = 10.0
MAX_ERROR_TEXT = 300


class UpstreamError(RuntimeError):
    """The API answered with an error. The message is short and has no stack trace."""


class HttpConnector:
    def __init__(
        self,
        base_url: str,
        auth_header: str,
        whoami_path: str,
        transport: httpx.BaseTransport | None = None,
    ):
        """`auth_header` is the full Authorization value for the service account, e.g.
        "token <key>:<secret>" for ERPNext. `transport` lets tests capture requests."""
        self.base_url = base_url.rstrip("/")
        self.whoami_path = whoami_path
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": auth_header, "Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    # --- the Connector interface ------------------------------------------------------

    def start(self, bindings: list[dict]) -> None:
        """At startup: every binding must be an HTTP one, and the key must work."""
        for binding in bindings:
            if binding.get("connector") != "http":
                raise BindingError(f"HttpConnector cannot run a {binding.get('connector')} tool")
        self.current_user()

    def run_read(self, binding: dict, arguments: dict) -> list[dict]:
        if binding["method"] != "GET":
            raise ValueError(f"run_read cannot run a {binding['method']} binding")
        return self._send(binding, arguments)

    def preview_write(self, binding: dict, arguments: dict) -> dict:
        """What the write would send, and the record as it is now (if the API has a GET
        for it). Sends at most one GET, so it is safe on the read-only key."""
        request = self.build_request(binding, arguments)
        preview = {
            "operation": binding["method"],
            "path": request.url.raw_path.decode("ascii"),
            "body": body_of(binding, arguments),
            "rows_now": [],
        }
        if binding.get("current_state_path"):
            current = {**binding, "method": "GET", "path": binding["current_state_path"]}
            path_only = {
                p["name"]: arguments[p["name"]] for p in binding["params"] if p["in"] == "path"
            }
            preview["rows_now"] = self._send(current, path_only)
        return preview

    def run_write(self, binding: dict, arguments: dict) -> list[dict]:
        if binding["method"] == "GET":
            raise ValueError("run_write cannot run a GET binding")
        return self._send(binding, arguments)

    def current_user(self) -> str:
        response = self.client.get(self.whoami_path)
        check_status(response)
        return response.json()["message"]

    def close(self) -> None:
        self.client.close()

    # --- building and sending requests ------------------------------------------------

    def build_request(self, binding: dict, arguments: dict) -> httpx.Request:
        """The HTTP request for a tool call. Only arguments the binding names are used."""
        path = binding["path"]
        query = {}
        for param in binding["params"]:
            name = param["name"]
            if name not in arguments:
                continue
            value = arguments[name]
            if param["in"] == "path":
                # safe="" also encodes "/", so a value can never add path segments.
                path = path.replace("{" + name + "}", quote(str(value), safe=""))
            elif param["in"] == "query":
                query[name] = json.dumps(value) if param.get("json") else value
        if "{" in path:
            raise ValueError(f"Missing a path argument for {binding['path']}")
        body = body_of(binding, arguments)
        return self.client.build_request(
            binding["method"], path, params=query or None, json=body if body else None
        )

    def _send(self, binding: dict, arguments: dict) -> list[dict]:
        response = self.client.send(self.build_request(binding, arguments))
        if response.status_code == 404:
            raise NoSuchRow(f"No record at {binding['path']} for {path_values(binding, arguments)}")
        check_status(response)
        data = response.json()
        if binding.get("response_field"):
            data = data[binding["response_field"]]
        return data if isinstance(data, list) else [data]


def body_of(binding: dict, arguments: dict) -> dict:
    return {
        param["name"]: arguments[param["name"]]
        for param in binding["params"]
        if param["in"] == "body" and param["name"] in arguments
    }


def path_values(binding: dict, arguments: dict) -> dict:
    return {p["name"]: arguments.get(p["name"]) for p in binding["params"] if p["in"] == "path"}


def check_status(response: httpx.Response) -> None:
    """Raise UpstreamError for an error answer, with the API's own short message only.
    ERPNext error bodies also carry a Python traceback (`exc`), which is never kept."""
    if response.is_success:
        return
    message = ""
    try:
        body = response.json()
        message = body.get("exception") or body.get("message") or body.get("exc_type") or ""
    except (ValueError, AttributeError):
        message = ""
    message = " ".join(str(message).split())[:MAX_ERROR_TEXT]
    raise UpstreamError(
        f"The API answered {response.status_code}: {message or response.reason_phrase}"
    )
