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
- MAR's `/config.sh` writes `~/.omp/agent`; with the container home symlink and
  `PI_CODING_AGENT_DIR` pointing at `/data/omp-home/.omp/agent`, the config
  survives container recreate. Verify with `omp config path` after a recreate.
- `omp usage --json --provider <id>` is fast and safe (no model prompt); its
  limits carry `window.id`, `amount.unit`, `amount.remaining` and
  `window.resetsAt`. Balance-only rows have `window: null`.
- Usage-capable providers must be called even when a pool has no windows yet;
  otherwise an OMP account can never create its first 5h/weekly/monthly rows.
- OMP model references use the catalog provider id (`opencode-go`,
  `commandcode`, `zai`, `anthropic`), not necessarily MAR's provider id.
- `python-multipart` is required for Starlette form parsing even though the
  dashboard otherwise uses only GET forms; keep it in runtime requirements.
- The provided classic GitHub token works but carries write scopes; doctor
  warns. Prefer a fine-grained read-only token for long-term use.
