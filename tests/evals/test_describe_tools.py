"""Tests for generator/describe_tools.py with a fake model: above all, that held-out
tasks never reach a prompt, and that only descriptions are written."""

import json

import pytest

from evals.gemini import Gemini
from evals.run_evals import evaluate, load_tasks, load_tools
from generator.describe_tools import (
    dev_failures,
    failures_by_tool,
    propose,
    write_overrides,
)
from generator.generate import apply_overrides, load_overrides

NEW_TEXT = "Find orders by status, customer or date. Use demo_get_orders_by_id for one known id."


@pytest.fixture(scope="module")
def tools():
    return load_tools()


@pytest.fixture
def results(fake_client, tools):
    """A run where the model fails one dev task and every held-out task."""
    tasks = load_tasks(tools)
    answers = {}
    for task in tasks:
        if task["split"] == "held_out":
            answers[task["request"]] = ("demo_get_products_by_id", {"id": 1})
        else:
            answers[task["request"]] = (task["tool"], dict(task["args"]))
    first_dev_orders = next(t for t in tasks if t["tool"] == "demo_search_orders")
    answers[first_dev_orders["request"]] = ("demo_get_orders_by_id", {"id": 1})
    return evaluate(Gemini(fake_client(answers), "m", 50), tasks, tools, repeats=1)


def test_only_dev_failures_are_used(results):
    failures = dev_failures(results)
    assert [failure["split"] for failure in failures] == ["dev"]
    assert set(failures_by_tool(failures)) == {"demo_search_orders", "demo_get_orders_by_id"}


def test_held_out_requests_never_appear_in_a_prompt(results, tools, fake_client):
    client = fake_client(text=NEW_TEXT)
    propose(Gemini(client, "m", 14), tools, dev_failures(results))
    prompts = "\n".join(contents for contents, _ in client.models.requests)
    held_out = [r["request"] for r in results["records"] if r["split"] == "held_out"]
    assert held_out and not any(request in prompts for request in held_out)
    assert len(client.models.requests) == 2  # one call per tool involved


def test_proposals_that_are_too_short_are_skipped(results, tools, fake_client):
    assert propose(Gemini(fake_client(text="Orders."), "m", 14), tools, dev_failures(results)) == {}


def test_overrides_are_merged_and_load_back(tmp_path, tools):
    path = tmp_path / "description_overrides.yaml"
    write_overrides({"demo_search_orders": NEW_TEXT}, path)
    write_overrides(
        {"demo_get_orders_by_id": "Get one order by its id: status, date, customer."}, path
    )
    overrides = load_overrides(path)
    assert set(overrides) == {"demo_search_orders", "demo_get_orders_by_id"}
    registry = {"tools": json.loads(json.dumps(tools))}
    apply_overrides(registry, overrides)  # valid for the real registry
    assert path.read_text().startswith("# Tool descriptions that replace")


def test_results_with_api_errors_are_refused(tmp_path, results):
    from generator.describe_tools import main

    results["complete"] = False
    path = tmp_path / "before.json"
    path.write_text(json.dumps(results))
    assert main(["--results", str(path)]) == 1
