## Project Rules

- Python 3.12, FastAPI, SQLite WAL, server-rendered Jinja templates, inline SVG
  charts. No external CDN or JavaScript chart library.
- One scheduler writes reservations; use `BEGIN IMMEDIATE` for reserve and
  control operations. Never let the API make scheduling decisions.
- Every window is computed in its own native unit. Never add overlapping
  windows or convert percentages to tokens/credits.
- Subscription-only execution: no paid overage, no extra-credit purchase, no
  account rotation. Real adapters require explicit opt-in and the provider's
  paid-fallback setting confirmed.
- Read-only GitHub by default; v1 has no push/PR/merge code path.
- Credentials never enter clone URLs, prompts, logs, artifacts or HTML.
- Tests must cover the stated scheduler case, stale/conflicting readings,
  delayed debits, duplicate dispatch, blocked fallback, recovery, empty backlog
  and the demo.
- Public repo: PR-only main with green `test` and `docker` checks, squash merge.
