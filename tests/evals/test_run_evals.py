"""Tests for evals/run_evals.py, evals/gemini.py and evals/tasks.yaml, with a fake model.

No API calls and no database: the scores here come from scripted answers, so they test
the scoring, the dev/held-out separation and the spend limit, not Gemini.
"""

from collections import Counter

import pytest

from evals.gemini import Gemini, SpendLimitReached, declarations
from evals.run_evals import args_match, evaluate, load_tasks, load_tools


@pytest.fixture(scope="module")
def tools():
    return load_tools()


@pytest.fixture(scope="module")
def tasks(tools):
    return load_tasks(tools)


def perfect_answers(tasks) -> dict:
    return {task["request"]: (task["tool"], dict(task["args"])) for task in tasks}


def test_tasks_are_50_split_35_dev_15_held_out(tasks):
    assert len(tasks) == 50
    assert Counter(task["split"] for task in tasks) == {"dev": 35, "held_out": 15}
    assert len({task["id"] for task in tasks}) == 50


def test_tasks_mix_languages_and_cover_every_tool(tasks, tools):
    assert set(Counter(task["language"] for task in tasks)) == {"english", "hinglish", "kanglish"}
    assert {task["tool"] for task in tasks} == {tool["name"] for tool in tools}


def test_a_task_naming_an_unknown_argument_is_refused(tools, tmp_path):
    path = tmp_path / "tasks.yaml"
    path.write_text(
        "tasks:\n  - {id: 1, split: dev, language: english, request: x,"
        " tool: demo_search_orders, args: {colour: red}}\n"
    )
    with pytest.raises(ValueError, match="no arguments"):
        load_tasks(tools, path)


@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        ({"city": "Mandya"}, {"city": " mandya", "limit": 20}, True),  # case, space, extras
        ({"id": 42}, {"id": 42.0}, True),  # JSON numbers may come back as floats
        ({"city": "Mandya"}, {"city": "Mandya district"}, False),
        ({"id": 120, "status": "shipped"}, {"id": 120}, False),  # a key argument missing
    ],
)
def test_args_match(expected, actual, ok):
    assert args_match(expected, actual) is ok


def test_perfect_answers_score_one_everywhere(fake_client, tasks, tools):
    model = Gemini(fake_client(perfect_answers(tasks)), "fake-model", max_calls=50)
    report = evaluate(model, tasks, tools, repeats=1)
    for split in ["dev", "held_out", "all"]:
        assert report["scores"][split]["tool_accuracy"] == 1.0
        assert report["scores"][split]["args_accuracy"] == 1.0
    assert report["api_calls"] == 50 and report["model"] == "fake-model"


def test_dev_and_held_out_are_scored_separately(fake_client, tasks, tools):
    answers = perfect_answers(tasks)
    held_out = [task for task in tasks if task["split"] == "held_out"]
    answers[held_out[0]["request"]] = ("demo_search_products", {})  # wrong tool
    answers[held_out[1]["request"]] = (held_out[1]["tool"], {})  # right tool, no args
    report = evaluate(Gemini(fake_client(answers), "m", 50), tasks, tools, repeats=1)
    scores = report["scores"]
    assert scores["dev"]["tool_accuracy"] == 1.0
    assert (scores["held_out"]["tool_correct"], scores["held_out"]["args_correct"]) == (14, 13)


def test_an_api_error_scores_as_a_miss_and_is_recorded(fake_client, tasks, tools):
    answers = perfect_answers(tasks)
    answers[tasks[0]["request"]] = RuntimeError("quota exceeded")
    report = evaluate(Gemini(fake_client(answers), "m", 50), tasks, tools, repeats=1)
    assert report["records"][0]["error"] == "RuntimeError: quota exceeded"
    assert report["scores"]["all"]["tool_correct"] == 49


def test_a_run_over_the_spend_limit_makes_no_calls(fake_client, tasks, tools):
    client = fake_client(perfect_answers(tasks))
    with pytest.raises(SpendLimitReached):
        evaluate(Gemini(client, "m", max_calls=60), tasks, tools, repeats=2)  # 100 > 60
    assert client.models.requests == []


def test_the_client_refuses_calls_past_its_limit(fake_client):
    model = Gemini(fake_client(), "m", max_calls=2)
    model.write_text("a")
    model.write_text("b")
    with pytest.raises(SpendLimitReached):
        model.write_text("c")


def test_repeats_report_the_spread(fake_client, tasks, tools):
    report = evaluate(Gemini(fake_client(perfect_answers(tasks)), "m", 100), tasks, tools, 2)
    assert report["scores"]["held_out.tool_accuracy"] == {"mean": 1.0, "min": 1.0, "max": 1.0}
    assert len(report["per_repeat"]) == 2


def test_requests_use_temperature_0_a_forced_tool_call_and_the_real_schemas(
    fake_client, tasks, tools
):
    client = fake_client(perfect_answers(tasks))
    Gemini(client, "m", 1).choose_tool(tasks[0]["request"], "instructions", declarations(tools))
    _, config = client.models.requests[0]
    assert config.temperature == 0
    assert config.tool_config.function_calling_config.mode == "ANY"
    assert config.automatic_function_calling.disable is True
    sent = {d.name: d.parameters_json_schema for d in config.tools[0].function_declarations}
    assert sent == {tool["name"]: tool["input_schema"] for tool in tools}


def api_error(code: int):
    from google.genai import errors

    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S"}})


def test_quota_exhausted_stops_the_whole_run(fake_client, tasks, tools):
    from evals.gemini import QuotaExhausted

    answers = perfect_answers(tasks)
    answers[tasks[3]["request"]] = api_error(429)
    client = fake_client(answers)
    with pytest.raises(QuotaExhausted):
        evaluate(Gemini(client, "m", 50), tasks, tools, repeats=1)
    assert len(client.models.requests) == 4  # stopped at the 4th task, no more calls


def test_an_overloaded_model_is_retried_and_each_try_counts(fake_client, tasks, tools):
    answers = perfect_answers(tasks)
    answers[tasks[0]["request"]] = api_error(503)  # fails on every try
    waits = []
    model = Gemini(fake_client(answers), "m", 60, sleep=waits.append)
    report = evaluate(model, tasks, tools, repeats=1)
    assert waits == [10, 30]
    assert report["api_calls"] == 52 and report["complete"] is False
    assert report["records"][0]["error"].startswith("APIError: 503")


def test_pace_spaces_requests_out(fake_client):
    waits = []
    model = Gemini(fake_client(), "m", 3, pace_seconds=5, sleep=waits.append)
    model.write_text("a")
    model.write_text("b")
    assert len(waits) == 1 and 4.9 < waits[0] <= 5  # no wait before the first request
