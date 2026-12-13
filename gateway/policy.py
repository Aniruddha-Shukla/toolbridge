"""Step 2 of the pipeline: decides whether a role may call a tool. Default-deny.

Called by gateway.pipeline (every tool call and tools/list; whether to mask PII),
gateway.approvals (who may approve) and the approvals CLI. Rules come from
config/policies.yaml; the format and why we chose YAML over Open Policy Agent are in
ADR 0008, the unmasked-PII setting in ADR 0010.

A call is allowed only if some rule matches all three of: role, access ("read" or
"write") and tool name (exact or a shell-style pattern like "demo_search_*"). There are no
"deny" rules and no rule order to reason about: no match means no.
"""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

ACCESS_TYPES = {"read", "write"}
RULE_KEYS = {"role", "access", "tools"}
TOP_LEVEL_KEYS = {"approver_roles", "unmasked_pii_roles", "rules"}


class PolicyError(ValueError):
    """config/policies.yaml is missing or malformed. The gateway refuses to start."""


@dataclass(frozen=True)
class Rule:
    role: str
    access: str
    tools: tuple[str, ...]

    def matches(self, role: str, tool_name: str, access: str) -> bool:
        if self.role != role or self.access != access:
            return False
        # fnmatchcase: case-sensitive, so "Search_*" does not match "search_orders".
        return any(fnmatchcase(tool_name, pattern) for pattern in self.tools)


@dataclass(frozen=True)
class Policy:
    rules: tuple[Rule, ...]
    approver_roles: frozenset[str]
    unmasked_pii_roles: frozenset[str]

    def is_allowed(self, role: str, tool_name: str, access: str) -> bool:
        return any(rule.matches(role, tool_name, access) for rule in self.rules)

    def can_approve(self, role: str) -> bool:
        return role in self.approver_roles

    def can_see_unmasked_pii(self, role: str) -> bool:
        """Masking is the default: only roles listed in unmasked_pii_roles skip it."""
        return role in self.unmasked_pii_roles


def load_policy(path: Path) -> Policy:
    """Read and strictly check the policy file. Any surprise is an error, never a guess:
    a typo such as `acess: write` must stop the gateway, not silently change who can do what.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise PolicyError(f"Cannot read {path}: {error}") from error
    if not isinstance(raw, dict) or set(raw) != TOP_LEVEL_KEYS:
        raise PolicyError(f"{path} must have exactly these keys: {sorted(TOP_LEVEL_KEYS)}")

    approver_roles = role_list(raw, "approver_roles")
    unmasked_pii_roles = role_list(raw, "unmasked_pii_roles")

    if not isinstance(raw["rules"], list) or not raw["rules"]:
        raise PolicyError("rules must be a non-empty list")
    rules = tuple(parse_rule(entry, number) for number, entry in enumerate(raw["rules"], 1))
    return Policy(
        rules=rules,
        approver_roles=frozenset(approver_roles),
        unmasked_pii_roles=frozenset(unmasked_pii_roles),
    )


def role_list(raw: dict, key: str) -> list[str]:
    """A list of role names; [] is allowed (nobody)."""
    roles = raw[key]
    if not isinstance(roles, list) or not all(isinstance(role, str) and role for role in roles):
        raise PolicyError(f"{key} must be a list of role names")
    return roles


def parse_rule(entry, number: int) -> Rule:
    where = f"rule {number}"
    if not isinstance(entry, dict) or set(entry) != RULE_KEYS:
        raise PolicyError(f"{where} must have exactly these keys: {sorted(RULE_KEYS)}")
    if not isinstance(entry["role"], str) or not entry["role"]:
        raise PolicyError(f"{where}: role must be a non-empty string")
    if entry["access"] not in ACCESS_TYPES:
        raise PolicyError(f"{where}: access must be one of {sorted(ACCESS_TYPES)}")
    tools = entry["tools"]
    if (
        not isinstance(tools, list)
        or not tools
        or not all(isinstance(tool, str) and tool for tool in tools)
    ):
        raise PolicyError(f"{where}: tools must be a non-empty list of names or patterns")
    return Rule(role=entry["role"], access=entry["access"], tools=tuple(tools))
