"""Proposes better tool descriptions from tool-selection eval failures on DEV tasks only.

Run by a developer after a baseline eval (needs GEMINI_API_KEY and GEMINI_MODEL in .env):
    uv run python -m generator.describe_tools                 # reads evals/results/before.json
    uv run python -m generator.describe_tools --dry-run       # show the prompts, call nothing
then review generator/description_overrides.yaml, run `uv run python -m generator.generate`
and evaluate again (`uv run python -m evals.run_evals --out after`).

Never looks at held-out tasks: records whose split is not "dev" are dropped as soon as
the results file is read, before anything else sees them (ADR 0011). Only descriptions
change; tool names and schemas never do (ADR 0012).

For each tool involved in a dev failure (the tool that should have been called, and the
one that was wrongly called), the model gets the tool's current description, the other
tools' descriptions and the failed requests, and writes a new description.
"""

import argparse
import json
import sys
from pathlib import Path

import yaml

from evals.gemini import Gemini
from generator.generate import OVERRIDES_FILE, load_overrides

PROJECT_DIR = Path(__file__).parent.parent
DEFAULT_RESULTS = PROJECT_DIR / "evals" / "results" / "before.json"
REGISTRY_FILE = PROJECT_DIR / "tools" / "registry.json"
DEFAULT_MAX_CALLS = 14  # at most one call per tool
MIN_LENGTH, MAX_LENGTH = 40, 1000

OVERRIDES_HEADER = """\
# Tool descriptions that replace the generated ones. Read by generator/generate.py.
#
# Written by generator/describe_tools.py from tool-selection eval failures on the *dev*
# tasks only (evals/tasks.yaml), then reviewed by a person before regenerating
# tools/registry.json. Only descriptions can be overridden: tool names, input schemas and
# bindings always come from the database and generator/config.yaml (ADR 0012).
#
# Format:  tool_name: "New description."  An unknown tool name is an error.

"""


def dev_failures(results: dict) -> list[dict]:
    """Failed records from dev tasks. Held-out records are dropped here and go no further."""
    dev_records = [record for record in results["records"] if record["split"] == "dev"]
    return [record for record in dev_records if not record["args_ok"]]


def failures_by_tool(failures: list[dict]) -> dict[str, list[dict]]:
    """Each failure counts against the expected tool, and against a wrongly chosen tool."""
    grouped: dict[str, list[dict]] = {}
    for failure in failures:
        involved = {failure["expected_tool"], failure["chosen_tool"]} - {None}
        for name in sorted(involved):
            grouped.setdefault(name, []).append(failure)
    return grouped


def describe_failure(failure: dict) -> str:
    return (
        f"- Request: {failure['request']!r}. Expected {failure['expected_tool']} with "
        f"{json.dumps(failure['expected_args'], ensure_ascii=False)}; the model called "
        f"{failure['chosen_tool']} with {json.dumps(failure['chosen_args'], ensure_ascii=False)}."
    )


def rewrite_prompt(tool: dict, others: list[dict], failures: list[dict]) -> str:
    other_lines = "\n".join(f"- {other['name']}: {other['description']}" for other in others)
    failure_lines = "\n".join(describe_failure(failure) for failure in failures)
    return f"""You improve the descriptions of tools that an AI agent chooses between.

Tool to rewrite: {tool["name"]}
Its arguments (JSON Schema): {json.dumps(tool["input_schema"], ensure_ascii=False)}
Its current description: {tool["description"]}

The other tools:
{other_lines}

In a test, the agent made these mistakes involving {tool["name"]}. Requests may be in
English, Hinglish or Kanglish (Hindi or Kannada words in Latin script):
{failure_lines}

Write a new description for {tool["name"]} so an agent calls it, with the right
arguments, exactly when it should, and calls another tool otherwise. Say what it
returns, when to use it, when to use a different tool instead, and how to fill its
arguments. Write for any request, not just the ones above, and do not quote them.
End with one example call in the form {tool["name"]}({{...}}). Plain text, at most
{MAX_LENGTH - 100} characters. Reply with the description only."""


def clean(text: str) -> str:
    """One plain paragraph: no code fences, wrapping quotes, line breaks or *emphasis*."""
    text = text.strip().removeprefix("```").removesuffix("```").strip().strip('"')
    return " ".join(text.replace("*", "").split())


def propose(model: Gemini | None, tools: list[dict], failures: list[dict]) -> dict[str, str]:
    """{tool name: new description}. With model=None (dry run), print prompts instead."""
    by_name = {tool["name"]: tool for tool in tools}
    proposals = {}
    for name, tool_failures in failures_by_tool(failures).items():
        others = [tool for tool in tools if tool["name"] != name]
        prompt = rewrite_prompt(by_name[name], others, tool_failures)
        if model is None:
            print(f"--- prompt for {name} ({len(tool_failures)} failures) ---\n{prompt}\n")
            continue
        text = clean(model.write_text(prompt))
        if not MIN_LENGTH <= len(text) <= MAX_LENGTH:
            print(f"Skipped {name}: the proposed description has {len(text)} characters")
            continue
        proposals[name] = text
    return proposals


def write_overrides(proposals: dict[str, str], path: Path = OVERRIDES_FILE) -> None:
    """Merge the proposals into the overrides file (earlier overrides of other tools stay)."""
    merged = load_overrides(path) | proposals
    body = yaml.safe_dump(
        {"tools": dict(sorted(merged.items()))}, allow_unicode=True, sort_keys=False, width=88
    )
    path.write_text(OVERRIDES_HEADER + body, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help="spend limit")
    parser.add_argument("--pace", type=float, default=0, help="seconds between requests")
    parser.add_argument("--dry-run", action="store_true", help="print prompts; no API calls")
    args = parser.parse_args(argv)

    if not args.results.exists():
        print(f"No {args.results}. Run first: uv run python -m evals.run_evals --out before")
        return 1
    results = json.loads(args.results.read_text(encoding="utf-8"))
    if not results.get("complete"):
        print(f"{args.results} has API errors; rerun the eval before rewriting anything.")
        return 1
    failures = dev_failures(results)
    if not failures:
        print("No dev failures: nothing to rewrite.")
        return 0
    tools = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))["tools"]
    model = None if args.dry_run else Gemini.from_env(args.max_calls, args.pace)
    proposals = propose(model, tools, failures)
    if args.dry_run:
        return 0
    write_overrides(proposals)
    print(f"Wrote {len(proposals)} descriptions to {OVERRIDES_FILE}: {sorted(proposals)}")
    print("Review them, then run: uv run python -m generator.generate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
