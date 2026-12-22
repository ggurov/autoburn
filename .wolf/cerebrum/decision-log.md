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
