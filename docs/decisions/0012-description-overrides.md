# 0012: Rewritten tool descriptions live in a reviewed overrides file

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 6

## Context

`generator/describe_tools.py` proposes better descriptions from eval failures.
CLAUDE.md says `tools/registry.json` is generated and never hand-edited, and the build
plan says rewriting must never change names or schemas and must produce something a
person can review.

## Options considered

1. **Write the new descriptions straight into `tools/registry.json`.** Breaks "never
   hand-edit": the next `generator.generate` would silently undo them, and the
   `--check` test would fail.
2. **Change the wording rules in `generator/tool_builder.py`.** Right for general lessons,
   but an LLM should not edit code.
3. **A data file of overrides applied by the generator** (chosen):
   `generator/description_overrides.yaml`, `{tool name: description}`.

## Decision

Option 3. `describe_tools` merges its proposals into the overrides file; a person reads
the diff, then runs `uv run python -m generator.generate`, which applies overrides after
building the tools and before validating. Only the `description` field can be replaced;
an override for an unknown tool, or a malformed file, stops the generator. The file is
committed, so every description change has a git diff and a commit message.

## Consequences

- The registry stays fully generated and `--check` keeps working.
- An override can go stale if a table changes; it still only replaces text, and the
  eval rerun shows whether it still helps.
- Lessons that hold for every tool should later move into `tool_builder.py` and the
  override be deleted.
