"""The README's results tables must match evals/results/ (evals/results_table.py)."""

from evals.results_table import README, build_tables, readme_with_tables


def test_readme_results_match_the_results_files():
    readme = README.read_text(encoding="utf-8")
    assert readme_with_tables(readme, build_tables()) == readme, (
        "README.md is out of date: run `uv run python -m evals.results_table --write`"
    )


def test_tables_cover_every_results_file():
    tables = build_tables()
    for name in ["pii.json", "before.json", "after.json", "after_variance.json", "latency.json"]:
        assert name in tables
