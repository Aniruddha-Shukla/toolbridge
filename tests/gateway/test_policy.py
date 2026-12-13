"""Tests for gateway/policy.py and config/policies.yaml: default-deny, checked as a matrix.

The expected decisions are written out by hand below, not computed from the rules, so a
change to policies.yaml that changes who can do what makes this test fail on purpose.
"""

import json

import pytest

from gateway.policy import PolicyError, load_policy
from gateway.settings import DEFAULT_POLICIES_FILE, DEFAULT_REGISTRY_FILE

READ_TOOLS = [
    "demo_get_customers_by_id",
    "demo_search_customers",
    "demo_get_invoices_by_id",
    "demo_search_invoices",
    "demo_get_order_items_by_id",
    "demo_search_order_items",
    "demo_get_orders_by_id",
    "demo_search_orders",
    "demo_get_products_by_id",
    "demo_search_products",
    "erpnext_list_customers",
    "erpnext_get_customer",
    "erpnext_list_items",
    "erpnext_get_item",
    "erpnext_list_sales_orders",
    "erpnext_get_sales_order",
]
WRITE_TOOLS = [
    "demo_create_customers",
    "demo_update_customers",
    "demo_create_orders",
    "demo_update_orders",
    "erpnext_create_customer",
    "erpnext_update_customer",
    "erpnext_create_sales_order",
]
SALES_WRITES = {
    "demo_create_customers",
    "demo_create_orders",
    "demo_update_orders",
    "erpnext_create_customer",
    "erpnext_create_sales_order",
}

# role -> the tools it may call. Every other (role, tool) pair must be denied.
EXPECTED_ALLOWED = {
    "viewer": set(READ_TOOLS),
    "sales": set(READ_TOOLS) | SALES_WRITES,
    "admin": set(READ_TOOLS) | set(WRITE_TOOLS),
}
# Roles with no rules, including near-misses of real ones.
UNKNOWN_ROLES = ["intern", "", "Admin", "admin ", "approver"]


def registry_access() -> dict[str, str]:
    """tool name -> "read"/"write", from the real registry."""
    tools = json.loads(DEFAULT_REGISTRY_FILE.read_text())["tools"]
    return {tool["name"]: "write" if tool["write"] else "read" for tool in tools}


@pytest.fixture(scope="module")
def policy():
    return load_policy(DEFAULT_POLICIES_FILE)


def test_matrix_covers_every_tool_in_the_registry():
    assert set(registry_access()) == set(READ_TOOLS) | set(WRITE_TOOLS)


MATRIX = [
    (role, tool, tool in EXPECTED_ALLOWED.get(role, set()))
    for role in [*EXPECTED_ALLOWED, *UNKNOWN_ROLES]
    for tool in READ_TOOLS + WRITE_TOOLS
]


@pytest.mark.parametrize(("role", "tool", "expected"), MATRIX)
def test_policy_matrix(policy, role, tool, expected):
    access = registry_access()[tool]
    assert policy.is_allowed(role, tool, access) is expected


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_a_read_tool_cannot_be_called_as_a_write_or_the_reverse(policy, tool):
    # viewer's rule says access: read. The same name asked for as "write" is denied.
    assert not policy.is_allowed("viewer", tool, "write")


def test_only_admin_approves(policy):
    assert policy.can_approve("admin")
    for role in ["viewer", "sales", "intern", ""]:
        assert not policy.can_approve(role)


# A valid start of a policy file, so each broken case below is broken for one reason only.
HEADER = "approver_roles: [admin]\nunmasked_pii_roles: []\n"

BROKEN_POLICIES = {
    "empty file": "",
    "not yaml": "rules: [",
    "no rules key": HEADER,
    "empty rules": HEADER + "rules: []",
    "unknown top-level key": HEADER + "rules:\n  - {role: viewer, access: read, tools: ['*']}\n"
    "default: allow",
    "typo in a rule key": HEADER + "rules:\n  - {role: viewer, acess: read, tools: ['*']}",
    "unknown access": HEADER + "rules:\n  - {role: viewer, access: delete, tools: ['*']}",
    "tools not a list": HEADER + "rules:\n  - {role: viewer, access: read, tools: '*'}",
    "empty tools": HEADER + "rules:\n  - {role: viewer, access: read, tools: []}",
    "missing role": HEADER + "rules:\n  - {access: read, tools: ['*']}",
    "approver_roles not a list": "approver_roles: admin\nunmasked_pii_roles: []\nrules:\n"
    "  - {role: viewer, access: read, tools: ['*']}",
    "no unmasked_pii_roles key": "approver_roles: [admin]\nrules:\n"
    "  - {role: viewer, access: read, tools: ['*']}",
    "unmasked_pii_roles not a list": "approver_roles: [admin]\nunmasked_pii_roles: admin\n"
    "rules:\n  - {role: viewer, access: read, tools: ['*']}",
}


def test_header_plus_one_rule_is_valid(tmp_path):
    """Guards the cases above: they must fail because of their one change, not the header."""
    path = tmp_path / "policies.yaml"
    path.write_text(HEADER + "rules:\n  - {role: viewer, access: read, tools: ['*']}")
    policy = load_policy(path)
    assert policy.is_allowed("viewer", "demo_search_orders", "read")
    assert not policy.can_see_unmasked_pii("admin")


def test_only_admin_sees_unmasked_pii(policy):
    assert policy.can_see_unmasked_pii("admin")
    for role in ["viewer", "sales", "intern", "", "Admin"]:
        assert not policy.can_see_unmasked_pii(role)


@pytest.mark.parametrize("content", BROKEN_POLICIES.values(), ids=BROKEN_POLICIES.keys())
def test_broken_policy_file_is_refused(tmp_path, content):
    path = tmp_path / "policies.yaml"
    path.write_text(content)
    with pytest.raises(PolicyError):
        load_policy(path)


def test_missing_policy_file_is_refused(tmp_path):
    with pytest.raises(PolicyError):
        load_policy(tmp_path / "missing.yaml")
