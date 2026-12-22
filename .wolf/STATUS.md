# STATUS — autoburn

_Updated 2026-12-22_

## 🚀 Next quest

- Verify one OMP-backed model end to end without overspending: confirm the
  selected provider's paid fallback is off, turn global dry-run off only after
  explicit authorization, select a repository in `/repos`, and let one job run.
  Acceptance: one headless OMP run produces a reviewable job/finding; usage
  reconciliation shows the debit; matrix row updated with the tested model and
  date; no metered API key was used.

## Context

- Branch: `main` (public `ggurov/autoburn`), PR-only ruleset with `test` and
  `docker` required checks.
- OMP `v19.8.9` is baked into the image at `/usr/local/bin/omp`; the image is
  ~638 MB. MAR's `/config.sh` was applied inside the container with `umask 077`
  and wrote all provider keys/config into the persistent
  `/data/omp-home/.omp`; `~/.omp` is a symlink there.
- GitHub is logged in as `ggurov`; the provided classic token has broad scopes
  (doctor warns: full `repo`). The dashboard `/repos` page lists the account's
  GitHub repositories server-side and never renders the token.
- Three OMP accounts exist: `omp-zai` (weekly exhausted), `omp-opencode`
  (capacity), `omp-command` (capacity). Usage is read through
  `omp usage --json --provider <id>`; OMP account windows are auto-created.
- Global **dry-run is ON**. No model prompt has been sent; no real allowance
  spent. No repositories are scheduled yet.
- Verification: 41 pytest tests pass; live Compose health, `/repos` page, OMP
  config persistence across recreate, MAR key sync, and OMP usage reads pass.
- Deep docs: `docs/SETUP.md`, `docs/PROVIDERS.md`, `docs/ARCHITECTURE.md`,
  `docs/DEMO.md`; protocol: `.wolf/SHARDS.md`.
