# 0011: Tool-selection evals: 50 tasks, held-out split, Gemini at temperature 0

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 6

## Context

Generated tool descriptions are only useful if an agent picks the right tool, with the
right arguments, from them. The build kit asks for 50 plain-language requests (English,
Hinglish, Kanglish) with the expected tool and key arguments, split 35 dev / 15 held-out;
a runner that sends each request plus the tool list to an LLM and scores tool and
argument match; and a rewriter that improves descriptions from dev failures without ever
looking at the held-out set. The LLM is Gemini via `google-genai` (PHASE_PROMPTS), at
temperature 0, with a cap on calls per run.

## Options considered

1. **Run the eval through the real gateway over MCP** (agent framework + MCP client).
   Most realistic, but it executes the tools, needs the database, and mixes agent
   behaviour (retries, multi-step plans) into a score that should be about descriptions.
2. **One forced function call per request** (chosen). Send the request, the gateway's own
   instructions and all 14 tool declarations (name, description, the exact JSON Schema)
   with function-calling mode `ANY`, record the first call, execute nothing.
3. **Exact argument match** vs **key arguments only**. Exact match punishes harmless
   extras such as `limit: 20`; we score only the arguments the task names.

## Decision

Option 2, with key-argument scoring:

- **tool accuracy**: the called tool is the expected one.
- **args accuracy**: the tool is right and every expected argument has the expected
  value. Text is compared ignoring case and extra spaces; `42.0` equals `42`. Extra
  arguments are ignored; a missing one is a miss. An API error is a miss and is listed.
- Dev and held-out scores are always reported separately (plus per language).
- Splits live in `evals/tasks.yaml` (`split: dev | held_out`). `generator/describe_tools.py`
  drops every non-dev record the moment it reads a results file; a test proves no
  held-out request reaches a prompt, and a mutation test proves that test bites.
- Overrides are kept only if the **held-out** scores improve (BUILD_PLAN check 3);
  otherwise they are reverted and the attempt is recorded.
- Repeatability: temperature 0, fixed seed, and `--repeats N` reports mean, min and max
  across identical runs.
- Spend limit: `--max-calls` (default 60 for the runner, 14 for the rewriter) is checked
  before the first call and enforced on every call; output is capped at 1,024 tokens per
  call. One 50-task run sends about 3,600 tokens of tool declarations per call
  (~180k input tokens per run) and at most ~51k output tokens.
- `evals/gemini.py` is the only file that imports `google-genai`, so tests replace the
  client with a fake and never call the API.
- The model is `GEMINI_MODEL` in `.env`, recorded in every results file. Chosen on
  2026-12-13: `models/gemini-3.5-flash-lite`. The first choice, `gemini-3.8-flash`, allows
  only 20 requests a day on the free tier (a full before/rewrite/after cycle needs ~115);
  the lite model allows 15 a minute, so runs use `--pace 5`. A 429 stops a run at once
  and writes nothing, so a quota limit can never be scored as wrong answers.

## Consequences

- 15 held-out tasks is a small sample: one task is 6.7 points. Differences of one or two
  tasks are noise, and the results must say so.
- Single-step only: a request that needs two calls (find the customer, then their
  invoices) is out of scope; tasks are written so one call answers them.
- Writes are scored like reads: the model picking `update_orders` is right even though
  the gateway would only create a pending approval.
