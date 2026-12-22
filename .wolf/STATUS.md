# STATUS — autoburn

_Updated 2026-12-22_

## 🚀 Next quest

- Verify the live provider adapters with real credentials and update each row
  in `autoburn/providers/matrix.py` + `docs/PROVIDERS.md` with the tested date:
  OpenCode Go usage schema, Command Code headless JSON, Codex app-server
  version quirks, Claude status-line availability, Cursor/Grok model flags.
  Acceptance: at least OpenCode Go read + one headless run verified with no
  paid fallback enabled; matrix rows updated; no real allowance spent without
  explicit authorization.

## Context

- Branch: `main` (public `ggurov/autoburn`), PR-only ruleset with `test` and
  `docker` required checks.
- Implementation is complete: scheduler/accounting, durable jobs, simulator,
  seven real adapters (Gemini dispatch disabled), CLI, dashboard, demo, tests.
- Verification: 33 pytest tests pass; demo 17/17; Compose build/health verified.
- Real integrations are implemented from docs checked 2026-12-22 but not run
  live; manual usage import is required for Command Code/Cursor/Z.ai/Gemini.
- Deep docs: `docs/SETUP.md`, `docs/PROVIDERS.md`, `docs/ARCHITECTURE.md`,
  `docs/DEMO.md`; protocol: `.wolf/SHARDS.md`.
