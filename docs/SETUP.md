# Setup

autoburn runs as one non-root Linux container with Docker Compose. State lives
on a named volume (`/data`); prompts and the editable example config live on a
bind mount (`/config`). The dashboard is published on host loopback only.

## Requirements

- Linux, WSL2 with Docker Desktop integration, or Docker Desktop.
- Docker Engine + Compose v2.
- A GitHub account and a repository you want reviewed.
- Subscriptions you are entitled to use; autoburn never buys credits or
  enables paid overages.

## Start

```sh
cd autoburn
docker compose up -d --build
docker compose exec --user autoburn autoburn sh
```

Inside that shell:

```sh
autoburn init
autoburn account add command-code --name command-1
autoburn account add command-code --name command-2
autoburn account add opencode --name opencode-1
autoburn github login
autoburn repo add owner/repo --ref main
autoburn prompt add quality /config/prompts/quality.md
autoburn doctor
autoburn plan --explain
autoburn enable --account opencode-1
```

Dashboard: <http://127.0.0.1:8765/>. Health: `curl 127.0.0.1:8765/healthz`.

The first container start runs `autoburn init --quiet` automatically if the
database is absent. The command above is idempotent.

### Host permissions

The image runs as UID/GID 1000 by default. On a host whose user is 1000, the
`./config` bind mount and named volume just work. Otherwise build with your
IDs and keep `/config` writable:

```sh
AUTOBURN_UID=$(id -u) AUTOBURN_GID=$(id -g) docker compose build
sudo chown -R "$(id -u):$(id -g)" config
```

Do not run the container as root.

## Accounts

An account is a subscription login. It has a provider, a harness, a model
allowlist, a home directory, and a pool (the shared allowance). Two logins can
share one pool; several models/harnesses can draw from one pool. Point the
accounts at the same `--pool` name when the provider counts them together.

```sh
autoburn account add opencode --name opencode-1 --pool opencode-go \
  --model opencode/grok-code --models opencode/grok-code,opencode/kimi-k3
autoburn account login opencode-1        # native OpenCode auth in its own HOME
```

Secret references are `env:NAME` or `file:/path` only; inline keys are refused.
Prefer secure entry, which writes a 0600 file:

```sh
autoburn account login zai-1              # prompts, or:
printf '%s\n' "$ZAI_KEY" | autoburn account login zai-1 --key-stdin
```

Each account gets `~/.local/share`, `~/.config`, OAuth tokens and model config
under `/data/accounts/<name>/home`; they survive image upgrades. OMP's
MAR-managed keys live in `/data/omp-home/.omp`, also persistent.

Use `autoburn shell --account <name>` for an account-scoped interactive shell.
The container's plain `autoburn sh` opens a shell as the same non-root user.

### Subscription-only confirmation

Some plans can silently fall back to prepaid credit or extra pay-as-you-go
credits. `autoburn enable` asks you to confirm the documented external setting
before enabling such an account:

- OpenCode Go: turn off **Use balance** and **Extra Usage** on the Go page.
- Command Code: keep extra credit balance at zero; never buy extra credits.
- Cursor / The X Subscription: do not add prepaid credit.
- Claude, Codex, Z.ai: plans stop at their included limits; autoburn still
  never consumes reset credits or buys credits.

Non-interactive enable requires `--yes`; it is an explicit acknowledgement,
not a bypass.

### Manual usage

Command Code, Cursor, Z.ai and Gemini expose subscription usage in provider
dashboards, not documented machine-readable APIs. Import readings:

```sh
autoburn usage record --account command-1 --kind monthly --unit credits \
  --remaining 8 --limit 10 --reset-at 2027-01-01T00:00:00Z
autoburn usage record --account zai-1 --kind 5h --unit percent \
  --remaining 72 --limit 100 --reset-at 2026-12-22T18:00:00Z
```

Manual readings are labelled `manual` and replace older readings for planning.
Keep them fresher than `stale_after_minutes` (default 120) or the account
pauses.

## GitHub

Use a **fine-grained read-only token**: repository permissions `Contents:
Read-only`, `Issues: Read-only`, `Metadata: Read-only`. autoburn never pushes.

```sh
autoburn github login                    # secure prompt, stores 0600
printf '%s\n' "$TOKEN" | autoburn github login --token-stdin
# optional OAuth device flow (read:user only; private repos need fine-grained):
GITHUB_CLIENT_ID=... autoburn github login --device
```

`doctor` warns when a classic token carries the full `repo` (read/write) scope.

## OMP harness and MAR keys

The image ships OMP pinned to `v19.8.9`. OMP is the harness for accounts whose
keys MAR manages. MAR is not a proxy: it writes the keys and model settings
into `/data/omp-home/.omp`, which is a named-volume path, so they survive an
image upgrade. The standard `~/.omp` path is a symlink to that directory.

Inside the container, apply every active MAR provider key:

```sh
umask 077
curl -fsSL "http://mar.nj02.gurov.us/config.sh?memory=on" | sh
omp config path                       # /data/omp-home/.omp/agent
omp usage --json --provider zai       # provider usage; no model prompt
```

The payload writes `agent/.env`, `config.yml`, `models.yml`, the status-line
extension and the SearXNG/Hindsight settings. Keys are mode 0600. Re-run it
after MAR rotates a key or an OAuth token expires.

Add an OMP-backed account for one model route. The model *must* be written as
`provider/model`; usage is filtered to that provider's OMP report:

```sh
autoburn account add omp --name omp-zai --pool zai \
  --model zai/glm-5.3-flash --models zai/glm-5.3-flash
autoburn enable --account omp-zai --yes
autoburn dry-run on                    # keep dispatch off until you choose repos
```

OMP can use every key MAR exported, including metered API keys. The
subscription-only confirmation is intentional: pick a model that is covered
by the plan and confirm the provider's paid-fallback setting before enabling
dispatch. OMP jobs run with `omp -p --no-session --approval-mode yolo` and
`PI_CODING_AGENT_DIR` pointing at the persistent agent directory.

## Repository picker

Open <http://127.0.0.1:8765/repos> after `autoburn github login`. The page lists
the repositories visible to the stored token (prefer a fine-grained read-only token). For each repository,
choose the branch and one or more enabled subscriptions, then save. A repository
with no selected subscriptions is saved but not scheduled. `stop scheduling`
removes its allowlist without deleting history.

The token is never rendered in the page. The list is fetched on the server
with the token; the browser only receives names and metadata and never sees a
clone credential. GitHub returns at most 500 repositories (five pages) per
load.

## Repositories, prompts, tasks

```sh
autoburn repo add owner/repo --ref main \
  --accounts opencode-1,command-1 \
  --checks "python -m pytest -q" \
  --prompts review-regressions,missing-tests,docs-vs-code
autoburn prompt add quality /config/prompts/quality.md
autoburn task add --repo owner/repo --title "audit retry path" --prompt quality
autoburn repo issues owner/repo --label autoburn   # optional labeled issues
```

Explicit tasks run before recurring idle prompts. Idle prompts are deduplicated
by repository, commit, scope and prompt version; an unchanged commit produces
no repeat work. Empty findings are a valid result.

The allowed accounts/models for each repository are stored in
`repo_accounts`; a repository with no allowlist does no work. Import the
example config to create all eight subscriptions at once:

```sh
autoburn config import /config/autoburn.example.toml
autoburn enable --account opencode-1
```

## Controls

```sh
autoburn plan --explain           # headroom, forecast, reserve, commitments, start-by
autoburn enable --account NAME
autoburn pause                    # global
autoburn resume
autoburn dry-run on               # plan only, never reserve or dispatch
autoburn account pause NAME       # account-specific
autoburn job list
autoburn job show 12              # findings, diff, checks, reservations
autoburn job cancel 12            # only before start
autoburn job resume 12            # explicit attempt after interruption/failure
autoburn job release 12           # release held reservations explicitly
autoburn findings list
autoburn findings accept 3        # dismiss | duplicate
```

The scheduler refreshes readings before dispatch and after completion, takes
the write lock before reserving, pauses on stale/conflicting data, refuses to
start inside the pre-reset margin, and requires a fresh reading for the next
cycle. One job per pool is the default.

## Safety model

- The image has no Docker socket mount; `doctor` flags one if it appears.
- Repository-provided agent config (`.claude`, `.cursor`, `.codex`,
  `.opencode`, `.mcp.json`, `AGENTS.md`, `CLAUDE.md`, Copilot instructions) is
  removed from every workspace before the harness runs.
- Git hooks are disabled (`core.hooksPath=/dev/null`) and the workspace is
  pinned to an exact commit. Clones use an askpass helper; the token is never in
  a URL, prompt, log or artifact.
- Provider credentials live only in that account's home/key file. Project
  checks run with a scrubbed environment and no token or provider key.
- v1 saves reports, findings, diffs and test output only. It never pushes,
  opens PRs or merges.

## Persistence and upgrades

`docker compose down` keeps the `/data` volume and `./config`.
`docker compose down -v` deletes state. Upgrades:

```sh
git pull
docker compose up -d --build
```

Migrations run automatically on any command that opens the database. Keep a
copy of the volume if you care about the job history.

## Tests and smoke

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
python -m pytest -q
autoburn demo setup && autoburn demo run
docker compose up -d --build && curl 127.0.0.1:8765/healthz
```

See [DEMO.md](DEMO.md), [PROVIDERS.md](PROVIDERS.md), and
[ARCHITECTURE.md](ARCHITECTURE.md).
