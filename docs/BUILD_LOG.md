# Build log

Append one entry per session: date, what changed, how it was verified, open issues.

---

## 2026-12-13: Phase 0, planning

**What changed**
- Created the folder skeleton (`demo_db/ generator/ gateway/ config/ tools/ connectors/
  evals/ tests/ docs/decisions/`), with `.gitkeep` files so empty folders can be committed.
- Wrote `CLAUDE.md` (summary, layout, commands, rules), `docs/ARCHITECTURE.md` (request
  path and approval diagrams, where-things-live table), `docs/BUILD_PLAN.md` (8 phases
  with acceptance checks), `docs/decisions/0000-template.md` and
  `docs/decisions/0001-why-an-mcp-gateway.md`.
- No feature code. `README.md`, `pyproject.toml`, `docker-compose.yml`, `.env.example`
  and `.gitignore` are deliverables of Phase 1.

**How it was verified**
- Checked local tools: uv 0.12.1, Docker 29.8.0 with Compose v5.5.1, git 2.50.1.
  System Python is 3.15.0, so the plan pins Python 3.12 through uv.
- `wc -l CLAUDE.md` is under 150 lines.

**Open issues**
- `docs/BUILD_PLAN.md` approved by the user on 2026-12-13. Questions Q1-Q4 (fake
  Aadhaar/PAN generation, which write tools to generate, targets, git init) are not
  answered yet; the recommended options apply until they are, except git init.
- Mermaid diagrams not yet checked in a renderer (GitHub or mermaid.live).
- The folder is not a git repository yet.
