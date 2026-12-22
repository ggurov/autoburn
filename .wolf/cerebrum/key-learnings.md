## Key Learnings

- SQLite second-resolution timestamps are not enough to order a reservation
  against snapshots taken in the same tick. Store the baseline snapshot id.
- A held reservation and the provider reading that already includes its debit
  must not both be subtracted. Reconcile before planning.
- Interrupted jobs must be in the dedupe state set; otherwise recovery causes a
  blind rerun of a potentially billed request.
- OpenCode Go's usage endpoint exists (`GET /inference/go/v1/usage`; 401 without
  a key) but the response schema must be confirmed live. Accept percent and
  credit fields defensively.
- Codex app-server returns both a legacy `rateLimits` view and a per-limit
  `rateLimitsByLimitId` map; deduplicate by limit id.
- Claude status-line `rate_limits` fields appear only after an API response and
  only for claude.ai Pro/Max/Ultra; read opportunistically, never prompt for
  usage.
- Removed repo-provided `.claude`/`AGENTS.md`/`.mcp.json` before running any
  harness; test it in the clone path.
- `docker compose exec SERVICE COMMAND` bypasses ENTRYPOINT; the documented
  `... autoburn sh` opens a plain shell, then use the `autoburn` CLI inside.
