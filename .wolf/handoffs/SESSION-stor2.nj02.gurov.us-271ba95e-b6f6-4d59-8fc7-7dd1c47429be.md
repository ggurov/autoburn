# Handoff — SESSION-stor2.nj02.gurov.us-271ba95e-b6f6-4d59-8fc7-7dd1c47429be

- Host: stor2.nj02.gurov.us
- Branch: main (public ggurov/autoburn)
- Date: 2026-12-22

## ✅ Done

- Baked OMP v19.8.9 into the image; persistent agent dir at /data/omp-home/.omp with PI_CODING_AGENT_DIR and ~/.omp symlink.
- Applied MAR's /config.sh inside the container; all provider keys, models.yml, config.yml and 0600 .env persisted across container recreate.
- Logged the container into GitHub as ggurov; added /repos server-side repository picker with per-repo branch and subscription selection and stop-scheduling.
- Added OMP provider: usage from omp usage --json filtered by model prefix, auto-created windows, omp -p headless harness.
- Created OMP routes omp-zai, omp-opencode, omp-command; verified usage reads and plans. Global dry-run is ON; no model prompt sent.
- Verified 41 tests, Compose health, live /repos page, no token in HTML.

## 🚀 Next quest

- Confirm paid-fallback settings, turn dry-run off explicitly, select one repo in /repos, run one OMP job, reconcile its debit, and update the OMP matrix row. Acceptance: one reviewable finding/diff/check artifact and one reconciled reservation; no metered API key used.

## Context

- Classic GitHub token is broad (doctor warns); replace with fine-grained read-only before wider use.
- OMP is pinned; rebuilding downloads the signed binary. Container image ~638 MB.
- `docker compose exec --user autoburn autoburn sh` opens a shell; run `autoburn` commands inside.
- Keep provider keys only in /data; never print .env values.
