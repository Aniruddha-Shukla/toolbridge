# 0008: Policy format: plain YAML rules, not Open Policy Agent

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 4

## Context

The gateway must decide, for every call, whether a role may use a tool. CLAUDE.md
requires default-deny: a call is allowed only if a rule explicitly allows that
role x tool x read/write, and an unknown tool, unknown role, missing rule or config error
all mean deny. The build kit asks for a decision record comparing YAML rules with Open
Policy Agent (OPA). The rules must be readable by a reviewer in a git diff, and I must be
able to explain the evaluation code completely.

## Options considered

1. **Open Policy Agent (Rego).** The industry standard for policy as code. Strengths:
   expressive (rules can look at arguments, time, attributes), policies can be unit-tested
   with `opa test`, decisions can be logged centrally, and one engine can serve many
   services. Costs here: another service to run (or a WASM build to embed), a new
   language (Rego) to learn and explain, and a network or FFI hop on every call. Rego's
   default-deny is a convention you write yourself (`default allow := false`), so a badly
   written rule can still allow too much.
2. **Plain YAML rules evaluated by ~40 lines of Python** (chosen). `config/policies.yaml`
   lists `approver_roles` and `rules`; each rule is `{role, access, tools}` where `tools`
   are exact names or shell-style patterns (`"*"`, `"search_*"`, matched with
   case-sensitive `fnmatchcase`).
3. **Rules as Python code.** Flexible, but a policy change becomes a code change, and
   non-programmers cannot review it.

## Decision

Option 2. Evaluation is "allowed if any rule matches role AND access AND tool name";
there are no deny rules and no rule order, so there is nothing to reason about except
"is there a matching allow rule?". Loading is strict: exact key sets at every level,
`access` must be `read` or `write`, `tools` a non-empty list. A typo such as
`acess: read` is a `PolicyError`, and the gateway refuses to start (fail closed) rather
than guess.

The access type of a tool (read or write) comes from the registry, not from the request,
so asking for a write tool "as a read" matches nothing.

## Consequences

- `tests/gateway/test_policy.py` holds a hand-written role x tool matrix (5 roles x 14
  tools, including unknown and near-miss roles like `Admin`). Changing who can do what
  makes it fail until the expected table is updated, so every change is deliberate.
- Rules cannot look at arguments ("sales may only update orders of their own
  customers") or time. If that is ever needed, OPA (or Cedar) becomes the better choice,
  behind the same `Policy.is_allowed(role, tool, access)` interface.
- The demo policy: viewer reads everything; sales reads everything and may request
  `create_customers`, `create_orders`, `update_orders`; admin may request any write and
  is the only approver role.
