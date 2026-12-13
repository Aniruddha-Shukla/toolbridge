"""Tool-selection evals: does a model pick the right tool and arguments for a request?

Run by a developer (needs GEMINI_API_KEY and GEMINI_MODEL in .env):
    uv run python -m evals.run_evals --out before        # all 50 tasks -> results/before.json
    uv run python -m evals.run_evals --out after          # after describe_tools + generate
    uv run python -m evals.run_evals --dry-run            # check everything, call nothing
    uv run python -m evals.run_evals --list-models        # which models the key can use
    add --pace 5 on a free-tier key (at most 12 requests a minute)

Each request in evals/tasks.yaml is sent once (per repeat) with all 14 tools from
tools/registry.json and the gateway's own instructions, exactly what an MCP client sees.
The model must answer with one tool call; nothing is executed. Scores (ADR 0011):
  tool accuracy: the called tool is the expected one
  args accuracy: the tool is right AND every expected key argument has the expected value
                 (text compared ignoring case and extra spaces; other arguments ignored)
Dev and held-out scores are always reported separately. A run that hits the key's quota
stops at once and writes nothing; a run with any other API error is marked incomplete,
and generator/describe_tools.py refuses to use it.
"""

import argparse
import hashlib
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

import yaml

from evals.gemini import Gemini, QuotaExhausted, SpendLimitReached, declarations, list_models
from gateway.mcp_server import INSTRUCTIONS

EVALS_DIR = Path(__file__).parent
TASKS_FILE = EVALS_DIR / "tasks.yaml"
RESULTS_DIR = EVALS_DIR / "results"
REGISTRY_FILE = EVALS_DIR.parent / "tools" / "registry.json"
SPLITS = ["dev", "held_out"]
DEFAULT_MAX_CALLS = 60  # 50 tasks + a little room; raise it deliberately for --repeats


# The 50 tasks are about the demo database. ERPNext's tools (Phase 7) are left out so the
# scores stay comparable with the Phase 6 results.
EVAL_SYSTEM = "demo"


def load_tools(path: Path = REGISTRY_FILE) -> list[dict]:
    tools = json.loads(path.read_text(encoding="utf-8"))["tools"]
    return [tool for tool in tools if tool["system"] == EVAL_SYSTEM]


def load_tasks(tools: list[dict], path: Path = TASKS_FILE) -> list[dict]:
    """The tasks, checked against the registry so a typo cannot silently score as a miss."""
    schemas = {tool["name"]: tool["input_schema"] for tool in tools}
    tasks = yaml.safe_load(path.read_text(encoding="utf-8"))["tasks"]
    for task in tasks:
        where = f"task {task['id']}"
        if task["split"] not in SPLITS:
            raise ValueError(f"{where}: split must be one of {SPLITS}")
        if task["tool"] not in schemas:
            raise ValueError(f"{where}: unknown tool {task['tool']}")
        unknown = set(task["args"]) - set(schemas[task["tool"]]["properties"])
        if unknown:
            raise ValueError(f"{where}: {task['tool']} has no arguments {sorted(unknown)}")
    return tasks


def normalise(value):
    """Compare 'Mandya' with 'mandya ' and 42 with 42.0 as equal."""
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def args_match(expected: dict, actual: dict) -> bool:
    return all(
        name in actual and normalise(actual[name]) == normalise(value)
        for name, value in expected.items()
    )


def run_tasks(model: Gemini, tasks: list[dict], tools: list[dict], repeat: int = 1) -> list[dict]:
    tool_declarations = declarations(tools)
    records = []
    for number, task in enumerate(tasks, 1):
        record = {
            "id": task["id"],
            "split": task["split"],
            "language": task["language"],
            "repeat": repeat,
            "request": task["request"],
            "expected_tool": task["tool"],
            "expected_args": task["args"],
        }
        try:
            chosen, arguments = model.choose_tool(task["request"], INSTRUCTIONS, tool_declarations)
            record["error"] = None
        except (SpendLimitReached, QuotaExhausted):
            raise  # stop the whole run: these say nothing about the descriptions
        except Exception as error:  # an API error scores as a miss, and is listed
            chosen, arguments = None, {}
            record["error"] = f"{type(error).__name__}: {error}"[:300]
        record["chosen_tool"] = chosen
        record["chosen_args"] = arguments
        record["tool_ok"] = chosen == task["tool"]
        record["args_ok"] = record["tool_ok"] and args_match(task["args"], arguments)
        records.append(record)
        outcome = "error" if record["error"] else "ok" if record["args_ok"] else "miss"
        print(f"  [{number}/{len(tasks)}] task {task['id']}: {outcome}", file=sys.stderr)
    return records


def accuracy(records: list[dict]) -> dict:
    count = len(records)
    tool_ok = sum(record["tool_ok"] for record in records)
    args_ok = sum(record["args_ok"] for record in records)
    return {
        "tasks": count,
        "tool_correct": tool_ok,
        "args_correct": args_ok,
        "tool_accuracy": round(tool_ok / count, 3) if count else None,
        "args_accuracy": round(args_ok / count, 3) if count else None,
    }


def summarise(records: list[dict]) -> dict:
    """Accuracy per split (never mixed), per language within each split, and overall."""
    summary = {}
    for split in SPLITS:
        in_split = [record for record in records if record["split"] == split]
        languages = sorted({record["language"] for record in in_split})
        summary[split] = accuracy(in_split) | {
            "by_language": {
                language: accuracy([r for r in in_split if r["language"] == language])
                for language in languages
            }
        }
    summary["all"] = accuracy(records)
    return summary


def spread(per_repeat: list[dict]) -> dict:
    """With --repeats > 1: how much the scores moved between identical runs."""
    result = {}
    for split in [*SPLITS, "all"]:
        for score in ["tool_accuracy", "args_accuracy"]:
            values = [summary[split][score] for summary in per_repeat]
            if None in values:
                continue
            result[f"{split}.{score}"] = {
                "mean": round(statistics.mean(values), 3),
                "min": min(values),
                "max": max(values),
            }
    return result


def descriptions_fingerprint(tools: list[dict]) -> str:
    """Short hash of all descriptions, so before/after results show which text was used."""
    text = json.dumps({tool["name"]: tool["description"] for tool in tools}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def evaluate(model: Gemini, tasks: list[dict], tools: list[dict], repeats: int) -> dict:
    planned = len(tasks) * repeats
    if planned > model.max_calls:
        raise SpendLimitReached(
            f"This run needs {planned} API calls but --max-calls is {model.max_calls}"
        )
    records, per_repeat = [], []
    for repeat in range(1, repeats + 1):
        repeat_records = run_tasks(model, tasks, tools, repeat)
        records += repeat_records
        per_repeat.append(summarise(repeat_records))
    return {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": model.model,
        "temperature": 0,
        "repeats": repeats,
        "api_calls": model.calls_made,
        # False if any request failed with an API error: not usable as a baseline.
        "complete": not any(record["error"] for record in records),
        "descriptions": descriptions_fingerprint(tools),
        "scores": per_repeat[0] if repeats == 1 else spread(per_repeat),
        "per_repeat": per_repeat,
        "records": records,
    }


def print_report(report: dict) -> None:
    print(f"Model {report['model']}, {report['repeats']} repeat(s), {report['api_calls']} calls")
    first = report["per_repeat"][0]
    for split in [*SPLITS, "all"]:
        block = first[split]
        if not block["tasks"]:
            continue
        print(
            f"  {split:9} {block['tasks']:3} tasks   tool {block['tool_accuracy']:.3f}"
            f"   args {block['args_accuracy']:.3f}"
        )
    if report["repeats"] > 1:
        for name, values in report["scores"].items():
            print(f"  {name}: mean {values['mean']} (min {values['min']}, max {values['max']})")
    errors = sum(1 for record in report["records"] if record["error"])
    if errors:
        print(f"  INCOMPLETE: {errors} API errors, scored as misses (see the records)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="latest", help="results file name, e.g. before")
    parser.add_argument("--split", choices=[*SPLITS, "all"], default="all")
    parser.add_argument("--repeats", type=int, default=1, help="identical runs, for variance")
    parser.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS, help="spend limit")
    parser.add_argument(
        "--pace", type=float, default=0, help="seconds between requests (free-tier limits)"
    )
    parser.add_argument("--dry-run", action="store_true", help="check inputs; no API calls")
    parser.add_argument("--list-models", action="store_true")
    args = parser.parse_args(argv)

    if args.list_models:
        print("\n".join(list_models()))
        return 0
    tools = load_tools()
    tasks = [t for t in load_tasks(tools) if args.split == "all" or t["split"] == args.split]
    if args.dry_run:
        declarations(tools)  # builds and validates every declaration offline
        print(f"{len(tasks)} tasks x {args.repeats} repeat(s) = {len(tasks) * args.repeats}")
        print(f"API calls, limit {args.max_calls}; {len(tools)} tools declared. Nothing sent.")
        return 0

    try:
        model = Gemini.from_env(args.max_calls, args.pace)
        report = evaluate(model, tasks, tools, args.repeats)
    except (SpendLimitReached, QuotaExhausted) as error:
        print(f"Stopped, nothing written: {str(error)[:600]}", file=sys.stderr)
        return 1
    print_report(report)
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{args.out}.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
