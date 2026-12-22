# Architecture

## One process, two loops

`autoburn supervisor` starts the scheduler thread and FastAPI/Uvicorn in one
container. `autoburn run --once` executes one tick synchronously; `serve` runs
only the dashboard. The scheduler is the only writer that reserves capacity.
API reads use separate SQLite connections; writes take `BEGIN IMMEDIATE`.

## Data

SQLite in WAL mode, migrations in `autoburn/migrations/`:

- `pools` — a shared allowance. Two accounts on one pool are debited once.
- `accounts` — subscription, harness, model, key reference, home, allowlist,
  opt-in, pause and paid-fallback confirmation.
- `windows` — one row per pool/window (5h, weekly, monthly), native unit,
  limit, reset time, reserve override, forecast override, default job cost.
- `usage_snapshots` — timestamped UTC readings with source (`provider`,
  `manual`, `simulator`), precision, reset time and raw-safe metadata.
- `repos`, `repo_accounts` — allowlisted accounts/models per repository.
- `prompts` — versioned Markdown; versions change when content changes.
- `tasks` — explicit, issue and idle work with priority and dedupe keys.
- `jobs` — durable queue and history (state, SHA, scope, prompt, costs,
  timestamps, usage delta, findings count, error, attempt).
- `reservations` — one held/converted/released row per window and job, with
  the baseline snapshot id used to reconcile the exact debit.
- `findings`, `artifacts`, `commit_reviews`, `job_stats`, `events`,
  `sim_state`.

## Headroom

For every window, in its own unit:

```
headroom = max(0, remaining - forecast_interactive - reserve - held_commitments)
```

`reserve` defaults to 5% of the limit (overridable per window).
`forecast_interactive` excludes attributable autoburn deltas and falls back to
a conservative fraction of the limit during cold start. Windows are never
added together and percentages are never converted to tokens/credits. A job
must fit every window of its pool.

A reservation stores the latest snapshot id at reservation time. It is
reconciled only when a later reading shows the debit (or a manual/provider-less
estimate is labelled as such). Until then it remains a commitment; this is why
a delayed debit is not double counted and why a reading that already includes
the debit releases it before the next plan.

## Scheduling

1. Recover interrupted jobs (never rerun automatically).
2. Refresh readings; reconcile reservations against newer snapshots.
3. Build decisions for every enabled account: paused, not opted in, missing
   fallback confirmation, unsupported execution, stale/conflicting reading,
   awaiting post-reset reading, pre-reset margin, no headroom, pool busy.
4. Seed idle prompts only when explicit tasks are absent and the HEAD has not
   been reviewed.
5. Rank tasks: explicit before idle, priority, repository fairness, age.
6. Choose the eligible account whose pool expires earliest that fits every
   window. Compute the latest safe start backwards from each reset:
   `reset - margin - ceil(jobs/concurrency) * duration`.
7. Reserve atomically in `BEGIN IMMEDIATE`; recheck pool concurrency,
   deduplication, commitments and headroom. One job per pool by default.
8. Execute in a pinned workspace, save artifacts, insert findings, update
   job stats and commit reviews, refresh, reconcile.
9. On auth/rate-limit failure pause the account; on repeated task failure mark
   the task blocked; on restart mark running jobs interrupted with their
   reservations held for explicit review.

## Execution isolation

- Clone from GitHub with an askpass helper and a read-only token (or a local
  fixture path for the demo). Never a credential in a URL.
- Verify `HEAD == pinned SHA`.
- Remove repository-provided agent/tool config before the harness runs.
- Run the harness with `HOME` set to that account's private home; no other
  account keys or the GitHub token in its environment.
- Run repository checks with a scrubbed environment, no network token, no
  provider key, and a timeout.
- No Docker socket; no push/PR/merge code.

## Output

A job stores the redacted harness output, diff, findings JSON, checks JSON and
a prompt hash as artifacts. Findings are reviewable only when they have file,
line and evidence; otherwise they are stored as `needs_evidence`. The UI
distinguishes checks as `pass`, `fail` or `unrun`; zero findings is valid.

## OMP execution harness

The image ships OMP pinned to `v19.8.9`. MAR writes the provider keys,
`models.yml` and `config.yml` into `/data/omp-home/.omp` (persistent volume);
the container home has a symlink so the standard `~/.omp` path resolves there.
An `omp` account names one route as `provider/model`. Usage comes from
`omp usage --json --provider <id>`, filtered to the provider implied by that
model prefix; execution is `omp -p --no-session --approval-mode yolo --model
<provider/model> <prompt>` with `PI_CODING_AGENT_DIR` pointing at the persistent
agent dir. The repository picker writes the same `repos` and `repo_accounts`
rows as `autoburn repo add`; it never receives the GitHub token.

## Real providers

`autoburn/providers/` has one class per integration with separate
`read_usage` and harness execution paths. The matrix in
`autoburn/providers/matrix.py` (rendered as `docs/PROVIDERS.md` and
`/providers`) is the source of truth for auth, reset semantics, headless path,
billing behavior and what was actually tested.
