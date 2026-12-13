"""Tests for evals/score_pii.py and the labelled cases in evals/pii_cases.yaml.

No database needed. They check the data is well-formed and fake, and that the scoring
arithmetic is right; the scores themselves are a measurement, not a test.
"""

import re

import pytest

from evals.score_pii import load_cases, score


@pytest.fixture(scope="module")
def cases():
    return load_cases()


def test_there_are_100_cases_with_unique_ids_and_both_splits(cases):
    assert len(cases) == 100
    assert len({case["id"] for case in cases}) == 100
    assert {case["split"] for case in cases} == {"dev", "test"}


def test_cases_include_near_misses_without_pii(cases):
    assert sum(1 for case in cases if not case["pii"]) >= 30


def test_labelled_values_are_fake(cases):
    for case in cases:
        for item in case["pii"]:
            if item["type"] == "aadhaar":
                assert item["value"][0] in "01", case["id"]  # never issued (ADR 0003)
            if item["type"] == "email":
                assert re.search(r"@([\w.]+\.)?example\.com$", item["value"], re.I), case["id"]


def test_score_counts_exact_matches_only():
    checked = [
        {"expected": {("mobile", "9812345678")}, "found": {("mobile", "9812345678")}},
        {"expected": {("mobile", "09812345678")}, "found": {("mobile", "9812345678")}},
        {"expected": set(), "found": {("mobile", "7834561290"), ("pan", "ABCPK1234F")}},
    ]
    assert score(checked, "mobile") == {
        "tp": 1,
        "fp": 2,
        "fn": 1,
        "precision": 0.333,
        "recall": 0.5,
        "f1": 0.4,
    }
    assert score(checked, "email")["precision"] is None  # nothing found: no ratio
