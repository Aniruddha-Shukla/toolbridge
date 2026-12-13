"""The one place that talks to the Gemini API, for the Phase 6 evals.

Called by evals/run_evals.py (which tool would the model pick?) and
generator/describe_tools.py (rewrite a description). Reads GEMINI_API_KEY and GEMINI_MODEL
from .env. Tests replace `client` with a fake object, so they never call the API.

Every request uses temperature 0 and a fixed seed, so a rerun gives (nearly) the same
answers, and a capped output size, so a run's cost has a known upper bound.

Two API errors are handled here, because they say nothing about the descriptions:
- 429 (quota used up): stop the whole run at once. A free-tier key allows only a few
  requests per model per day; carrying on would score dozens of tasks as "wrong".
- 503 (model overloaded): wait and try again, at most twice. Every attempt counts
  towards the call limit.
Free-tier keys also limit requests per minute, so `pace_seconds` spaces calls out.
"""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

MAX_OUTPUT_TOKENS = 1024  # per request; thinking models count their thinking in this too
SEED = 0
RETRY_WAITS = [10, 30]  # seconds to wait before the 2nd and 3rd try after a 503


class SpendLimitReached(RuntimeError):
    """A run tried to make more API calls than its --max-calls allows."""


class QuotaExhausted(RuntimeError):
    """The API refused a request because the key's quota is used up (HTTP 429)."""


def model_settings() -> tuple[str, str]:
    """(api key, model name) from .env, or a clear error. The key is never printed."""
    load_dotenv()
    api_key = os.environ.get("GEMINI_API_KEY", "")
    model = os.environ.get("GEMINI_MODEL", "")
    if not api_key or api_key.startswith("change-me"):
        raise SystemExit("Set GEMINI_API_KEY in .env first (see .env.example).")
    if not model or model.startswith("change-me"):
        raise SystemExit(
            "Set GEMINI_MODEL in .env first. To see the models your key can use, run:\n"
            "  uv run python -m evals.run_evals --list-models"
        )
    return api_key, model


def list_models() -> list[str]:
    load_dotenv()
    client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))
    return sorted(model.name for model in client.models.list())


@dataclass
class Gemini:
    """A Gemini model with a hard cap on how many requests one run may make."""

    client: object  # genai.Client, or a fake in tests
    model: str
    max_calls: int
    pace_seconds: float = 0  # least time between two requests (per-minute rate limits)
    calls_made: int = field(default=0)
    sleep: Callable[[float], None] = field(default=time.sleep)  # tests pass a no-op
    last_call: float | None = field(default=None)

    @classmethod
    def from_env(cls, max_calls: int, pace_seconds: float = 0) -> "Gemini":
        api_key, model = model_settings()
        return cls(genai.Client(api_key=api_key), model, max_calls, pace_seconds)

    def _wait_for_pace(self) -> None:
        if self.last_call is not None:
            remaining = self.pace_seconds - (time.monotonic() - self.last_call)
            if remaining > 0:
                self.sleep(remaining)
        self.last_call = time.monotonic()

    def _generate(self, contents: str, config: types.GenerateContentConfig):
        for wait in [*RETRY_WAITS, None]:
            if self.calls_made >= self.max_calls:
                raise SpendLimitReached(f"Stopped at the limit of {self.max_calls} API calls")
            self.calls_made += 1
            self._wait_for_pace()
            try:
                return self.client.models.generate_content(
                    model=self.model, contents=contents, config=config
                )
            except errors.APIError as error:
                if error.code == 429:
                    raise QuotaExhausted(str(error)) from error
                if error.code != 503 or wait is None:
                    raise
                self.sleep(wait)

    def choose_tool(
        self, request: str, instructions: str, tools: list[types.FunctionDeclaration]
    ) -> tuple[str | None, dict]:
        """The tool the model calls for `request`, and its arguments. Mode ANY: the model
        must answer with a function call; we only record it, nothing is executed."""
        config = types.GenerateContentConfig(
            system_instruction=instructions,
            temperature=0,
            seed=SEED,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            tools=[types.Tool(function_declarations=tools)],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="ANY")
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        response = self._generate(request, config)
        calls = response.function_calls or []
        if not calls:
            return None, {}
        return calls[0].name, dict(calls[0].args or {})

    def write_text(self, prompt: str) -> str:
        """A plain text answer (used to propose a new tool description)."""
        config = types.GenerateContentConfig(
            temperature=0, seed=SEED, max_output_tokens=MAX_OUTPUT_TOKENS
        )
        return (self._generate(prompt, config).text or "").strip()


def declarations(tools: list[dict]) -> list[types.FunctionDeclaration]:
    """Registry tools as Gemini function declarations: the same name, description and
    JSON Schema an MCP client gets from the gateway."""
    return [
        types.FunctionDeclaration(
            name=tool["name"],
            description=tool["description"],
            parameters_json_schema=tool["input_schema"],
        )
        for tool in tools
    ]
