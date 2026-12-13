"""Fixtures for the eval tests: a fake Gemini client, so no test ever calls the API."""

from types import SimpleNamespace

import pytest


class FakeModels:
    """Stands in for genai.Client().models. `answers` maps a request to (tool, args) or
    to an exception to raise; `text` is returned for plain text prompts."""

    def __init__(self, answers: dict, text: str = ""):
        self.answers = answers
        self.text = text
        self.requests = []  # (contents, config) of every call, for the tests to inspect

    def generate_content(self, model, contents, config):
        self.requests.append((contents, config))
        answer = self.answers.get(contents)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            return SimpleNamespace(function_calls=None, text=self.text)
        name, args = answer
        return SimpleNamespace(function_calls=[SimpleNamespace(name=name, args=args)], text="")


@pytest.fixture
def fake_client():
    def make(answers: dict | None = None, text: str = ""):
        return SimpleNamespace(models=FakeModels(answers or {}, text))

    return make
