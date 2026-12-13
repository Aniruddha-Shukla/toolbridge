# 0013: A hand-written OpenAPI spec for ERPNext, and how specs become tools

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 7

## Context

Phase 7 adds ERPNext (v16.63.0, run locally with Docker) as a second customer system, to
show that ToolBridge is not Postgres-only. Its tools should come from an OpenAPI spec,
like the demo database's come from its schema.

ERPNext is built on Frappe. Its REST API (`/api/resource/<DocType>`) is generic: every
DocType gets the same list/get/create/update endpoints, and filters and fields are JSON
text in the query string. Frappe does not publish an OpenAPI description of these
endpoints for an ERPNext site, and the community generators are third-party apps that
would have to be installed into ERPNext.

## Options considered

1. **Install a third-party OpenAPI generator app into ERPNext.** Pros: covers every
   DocType. Cons: hundreds of operations an agent should never see; another app to trust
   and pin; still needs trimming by hand.
2. **Hand-write a minimal spec** for the few operations the demo needs. Pros: small
   enough to review line by line; we choose which fields are searchable (never personal
   data); checked against the running ERPNext's DocType metadata. Cons: must be kept in
   step with ERPNext by hand when the image version changes.
3. **No spec: hand-code ERPNext tools.** Cons: skips the point of the phase (a generator
   for REST APIs).

## Decision

Option 2: `connectors/erpnext/openapi.yaml` describes 9 operations on Customer, Item and
Sales Order (list and get for all three; create and update for Customer; create for Sales
Order). Every field name was checked against ERPNext v16.63.0's DocType metadata, which
caught one mistake (v16's Sales Order statuses include "To Pay", not "Closed").

`generator/openapi_parser.py` turns any OpenAPI **3.1** spec into tools with plain rules:

- one tool per operation, named `<system>_<operationId>` (operationIds must be snake_case);
- `GET` is a read; `POST`, `PUT`, `PATCH` and `DELETE` are writes and go through approvals;
- path and query parameters and the properties of a JSON request body become the tool's
  arguments, side by side (a clash is an error);
- a query parameter declared with `content: application/json` is sent as JSON text (how
  ERPNext's `filters` and `fields` work), so the spec describes ERPNext honestly instead
  of the gateway inventing friendlier parameters;
- only local `$ref`s, inlined so each tool's schema stands alone; OpenAPI 3.0, header and
  cookie parameters, and non-JSON bodies are refused with a clear error.

No vendor extensions (`x-...`) are needed. The one thing a spec cannot say, which response
field holds the result (`data` for ERPNext), lives in `generator/openapi_systems.yaml`.

## Consequences

- Agents see ERPNext's real filter syntax, e.g. `{"customer_name": ["like", "%kaveri%"]}`.
  The descriptions carry an example call; Phase 6-style evals could measure whether
  agents use it well.
- Personal-data fields (`mobile_no`, `email_id`, `tax_id`) are returned (and masked) but
  are not filters, because the closed `filters` schema does not list them; a test checks it.
- Upgrading the ERPNext image means re-checking the spec's field names (a short script
  against `frappe.desk.form.load.getdoctype`, recorded in the BUILD_LOG).
- Sales Orders are created as Draft; submitting them is not exposed as a tool.
