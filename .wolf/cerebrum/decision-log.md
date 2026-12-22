## Decision Log

- 2026-12-22: SQLite single DB in WAL mode, one scheduler thread + Uvicorn,
  per-request connections; no external queue/database.
- 2026-12-22: Reservation reconciliation is keyed by the snapshot id that
  existed at reservation time. A later reading is authoritative; a reading that
  already includes the debit releases the reservation first, preventing
  double counting.
- 2026-12-22: Shared pools are modelled as `pools`; accounts point at a pool.
  Account/model/harness are separate fields. Readings are per window, not per
  account, when the pool is shared.
- 2026-12-22: Explicit tasks get a task-scoped dedupe key; idle prompts dedupe
  by repo/HEAD/scope/prompt version and are skipped when HEAD was already
  reviewed.
- 2026-12-22: The simulator uses the production scheduler, queue, artifact and
  finding paths. Only the provider meters and harness are simulated.
- 2026-12-22: Gemini/Antigravity dispatch is disabled: consumer Code Assist
  sign-in ended 2026-06-18 and no documented subscription-only headless route
  was found. Monitor/import only.
- 2026-12-22: Dashboard is loopback-only; no auth layer in v1. Never expose it
  on a public interface without a reverse proxy and access control.
- 2026-12-22: OMP is installed in the image pinned to v19.8.9 and acts as the
  harness for MAR-backed accounts. Its config/keys live in
  `/data/omp-home/.omp`, with `PI_CODING_AGENT_DIR` set there and `~/.omp`
  symlinked so both standard OMP and MAR's export script work.
- 2026-12-22: OMP accounts name a route as `provider/model`; usage is filtered
  from `omp usage --json --provider <id>` by the model prefix. A balance row
  without a window is not an expiring allowance and is ignored.
- 2026-12-22: The GitHub repository picker is server-rendered; it fetches
  `/user/repos` with the stored token, writes `repos`/`repo_accounts`, and
  offers `stop scheduling` by removing the allowlist. Tokens never reach the
  template.
- 2026-12-22: The container remains in global dry-run after setup. Enabling
  real OMP dispatch is an explicit later action after paid-fallback review.
