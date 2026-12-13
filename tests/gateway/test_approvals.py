"""Phase 4 acceptance tests for write approvals (gateway/approvals).

A write only creates a pending request; an approved write runs exactly once, as
tb_writer; a rejected or expired one never runs; nobody approves their own request.
"""

import threading

import pytest

from demo_db.db import GATEWAY_DB, connect_as_admin
from gateway.approvals import ApprovalError

NEW_ORDER = {"customer_id": 7, "order_date": "2026-12-12", "status": "pending"}
# Seeded orders end on 2026-11-30, so orders on this date were made by these tests.
COUNT_TEST_ORDERS = "SELECT count(*) AS value FROM orders WHERE order_date = '2026-12-12'"


@pytest.fixture
def gateway_ready(gateway, clean_gateway_db, reseed_afterwards):
    return gateway


def request_new_order(gateway, caller) -> int:
    result = gateway.pipeline.run_call(caller, "demo_create_orders", NEW_ORDER)
    return result["approval_id"]


def approval_status(gateway, approval_id) -> str:
    return gateway.approvals.get(approval_id)["status"]


def test_write_returns_pending_with_preview_and_changes_nothing(
    gateway_ready, callers, demo_db_value
):
    before = demo_db_value("SELECT status AS value FROM orders WHERE id = 3")
    result = gateway_ready.pipeline.run_call(
        callers["sam"], "demo_update_orders", {"id": 3, "status": "cancelled"}
    )

    assert result["status"] == "pending_approval"
    assert isinstance(result["approval_id"], int)
    preview = result["preview"]
    assert preview["sql"].startswith("UPDATE orders SET status=%(status)s")
    assert preview["parameters"]["status"] == "cancelled"  # a bound value, not in the SQL
    assert preview["rows_now"][0]["id"] == 3
    # Nothing changed in the target table.
    assert demo_db_value("SELECT status AS value FROM orders WHERE id = 3") == before


def test_update_of_a_missing_row_is_refused_before_any_approval(gateway_ready, callers):
    from gateway.pipeline import ToolCallError

    with pytest.raises(ToolCallError, match="No orders row with id 999999"):
        gateway_ready.pipeline.run_call(
            callers["sam"], "demo_update_orders", {"id": 999999, "status": "shipped"}
        )
    assert gateway_ready.approvals.list_pending() == []


def test_approved_write_runs_exactly_once(gateway_ready, callers, demo_db_value):
    before = demo_db_value(COUNT_TEST_ORDERS)
    approval_id = request_new_order(gateway_ready, callers["sam"])
    assert demo_db_value(COUNT_TEST_ORDERS) == before

    result = gateway_ready.approvals.approve(callers["ada"], approval_id)
    assert result["status"] == "executed"
    assert result["rows"][0]["customer_id"] == 7
    assert demo_db_value(COUNT_TEST_ORDERS) == before + 1

    with pytest.raises(ApprovalError, match="not pending"):
        gateway_ready.approvals.approve(callers["abe"], approval_id)
    assert demo_db_value(COUNT_TEST_ORDERS) == before + 1
    assert approval_status(gateway_ready, approval_id) == "executed"


def test_two_approvers_at_once_still_run_the_write_once(gateway_ready, callers, demo_db_value):
    before = demo_db_value(COUNT_TEST_ORDERS)
    approval_id = request_new_order(gateway_ready, callers["sam"])
    outcomes = []
    start = threading.Barrier(2)

    def approve(caller):
        start.wait()  # both threads try at the same moment
        try:
            outcomes.append(gateway_ready.approvals.approve(caller, approval_id)["status"])
        except ApprovalError:
            outcomes.append("refused")

    threads = [threading.Thread(target=approve, args=(callers[n],)) for n in ("ada", "abe")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["executed", "refused"]
    assert demo_db_value(COUNT_TEST_ORDERS) == before + 1


def test_rejected_write_never_runs(gateway_ready, callers, demo_db_value):
    before = demo_db_value(COUNT_TEST_ORDERS)
    approval_id = request_new_order(gateway_ready, callers["sam"])

    assert gateway_ready.approvals.reject(callers["ada"], approval_id)["status"] == "rejected"
    with pytest.raises(ApprovalError, match="not pending"):
        gateway_ready.approvals.approve(callers["abe"], approval_id)

    assert demo_db_value(COUNT_TEST_ORDERS) == before
    assert approval_status(gateway_ready, approval_id) == "rejected"


def test_expired_request_never_runs(gateway_ready, callers, demo_db_value):
    before = demo_db_value(COUNT_TEST_ORDERS)
    approval_id = request_new_order(gateway_ready, callers["sam"])
    with connect_as_admin(GATEWAY_DB) as conn:
        conn.execute(
            "UPDATE approvals SET expires_at = now() - interval '1 minute' WHERE id = %s",
            (approval_id,),
        )

    with pytest.raises(ApprovalError, match="it is expired"):
        gateway_ready.approvals.approve(callers["ada"], approval_id)
    assert demo_db_value(COUNT_TEST_ORDERS) == before
    assert gateway_ready.approvals.list_pending() == []


def test_nobody_approves_their_own_request(gateway_ready, callers, demo_db_value):
    before = demo_db_value(COUNT_TEST_ORDERS)
    approval_id = request_new_order(gateway_ready, callers["ada"])  # an admin asks...
    with pytest.raises(ApprovalError, match="your own request"):
        gateway_ready.approvals.approve(callers["ada"], approval_id)  # ...and tries to approve
    assert approval_status(gateway_ready, approval_id) == "pending"
    assert demo_db_value(COUNT_TEST_ORDERS) == before


@pytest.mark.parametrize("approver", ["vera", "sam", "ivy"])
def test_only_approver_roles_can_approve_or_reject(gateway_ready, callers, approver):
    approval_id = request_new_order(gateway_ready, callers["ada"])
    with pytest.raises(ApprovalError, match="may not approve"):
        gateway_ready.approvals.approve(callers[approver], approval_id)
    with pytest.raises(ApprovalError, match="may not approve"):
        gateway_ready.approvals.reject(callers[approver], approval_id)
    assert approval_status(gateway_ready, approval_id) == "pending"


def test_unknown_approval_id_is_refused(gateway_ready, callers):
    with pytest.raises(ApprovalError, match="No approval with id 4242"):
        gateway_ready.approvals.approve(callers["ada"], 4242)


def test_approved_write_runs_as_tb_writer(gateway_ready):
    assert gateway_ready.writers["demo"].current_user() == "tb_writer"
    assert gateway_ready.readers["demo"].current_user() == "tb_reader"


def test_write_that_fails_in_the_database_is_marked_failed(gateway_ready, callers):
    # customer 999999 does not exist: the foreign key stops the INSERT.
    result = gateway_ready.pipeline.run_call(
        callers["sam"],
        "demo_create_orders",
        {"customer_id": 999999, "order_date": "2026-12-12", "status": "pending"},
    )
    outcome = gateway_ready.approvals.approve(callers["ada"], result["approval_id"])
    assert outcome["status"] == "failed"
    assert "ForeignKeyViolation" in outcome["error"]
    assert approval_status(gateway_ready, result["approval_id"]) == "failed"
