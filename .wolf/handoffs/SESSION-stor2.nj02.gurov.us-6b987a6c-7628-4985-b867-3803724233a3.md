# Handoff — SESSION-stor2.nj02.gurov.us-6b987a6c-7628-4985-b867-3803724233a3

- Host: stor2.nj02.gurov.us
- Branch: main (public ggurov/autoburn)
- Date: 2026-12-22

## ✅ Done

- Implemented autoburn v1: Python/FastAPI/SQLite WAL scheduler, durable jobs, atomic per-window reservations, forecasts, delayed-debit reconciliation, recovery, dedupe and findings.
- Added seven real provider adapters plus the deterministic simulator; provider matrix with sources checked 2026-12-22 and explicit missing pieces. Gemini dispatch disabled (consumer Code Assist ended 2026-06-18).
- Added non-root Dockerfile, Compose with /data volume + /config bind, healthcheck, migrations, starter prompts, all-eight example config with secret references only, CLI, account-scoped shell, dashboard, demo and tests.
- Verified: 33 pytest tests pass; demo 17/17; Compose build + health + CLI smoke; no real allowance spent.
- Logged four real defects in the wolf buglog (double-counted reservations, interrupted rerun, opencode percent parser, over-broad redaction).

## 🚀 Next quest

- Verify live adapters with real credentials and update each matrix row:
  OpenCode Go usage schema + one headless run; Command Code JSON output;
  Codex app-server version quirks; Claude status-line availability; Cursor/Grok
  model flags. Acceptance: OpenCode read + one headless run with paid fallback
  off; matrix updated with tested date; no allowance spent without explicit
  authorization.

## Context

- PR-only main with required checks `test` and `docker`; squash merges.
- Do not enable a real account without confirming its external
  subscription-only setting; enable prompts for it.
- Manual usage import required for Command Code, Cursor, Z.ai and Gemini until
  a supported usage API exists.
- Docker exec syntax: `docker compose exec --user autoburn autoburn sh` gives
  a shell; run `autoburn ...` inside it.
