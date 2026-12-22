# Implementation plan — autoburn

Short plan kept with the repo. The detailed operator docs live in `docs/`.

1. **State.** One SQLite database in WAL mode: pools, accounts, windows,
   snapshots, repos, prompts, tasks, durable jobs, reservations, findings,
   artifacts, reviewed commits. Migrations are numbered SQL files.
2. **Accounting.** Per-window headroom = `remaining - forecast_interactive -
   reserve - held_commitments`, each in its own native unit. Forecast excludes
   attributable autoburn deltas. Reservations are taken atomically before
   dispatch and reconciled only when a later provider reading includes them.
3. **Scheduling.** One scheduler loop with jitter/backoff. It refreshes readings
   before dispatch and after completion, blocks on stale or conflicting data,
   never starts inside the pre-reset margin, enforces one job per pool, and
   computes the latest safe start backwards from each reset.
4. **Work.** Prioritised backlog, optional labeled issues and recurring Markdown
   prompts. Deduplicate by repo/SHA/scope/prompt version. Read-only GitHub
   credential, clean pinned workspace, hooks disabled, credentials out of env
   for project checks, no Docker socket. Default output is a report plus a
   local patch; v1 never pushes.
5. **Providers.** A usage-read interface and an execution interface per
   provider, with a deterministic simulator and OpenCode Go as the first real
   adapter. Each integration records source URL, date checked, auth, scope,
   reset semantics, headless path, billing behavior and tested status.
6. **Surfaces.** CLI for setup and control, FastAPI dashboard on host loopback
   with server-rendered SVG charts, account-scoped shell for interactive logins,
   doctor/plan explain, and a credential-free demo on an accelerated clock.
7. **Verification.** Tests for the stated scheduler case, stale readings,
   delayed debits, duplicate dispatch, blocked paid fallback, overlapping
   windows, restart recovery, empty backlog, and the demo scenarios; Compose
   smoke test where Docker is available.
