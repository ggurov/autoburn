# autoburn

[![CI](https://github.com/ggurov/autoburn/actions/workflows/ci.yml/badge.svg)](https://github.com/ggurov/autoburn/actions/workflows/ci.yml)

Turn the included allowance of LLM subscriptions into reviewable work on your
GitHub repositories before it resets. Interactive work comes first; capacity is
left unused when there is no worthwhile work.

- One non-root Linux container with Docker Compose; one scheduler; SQLite in WAL
  mode; server-rendered FastAPI dashboard with local SVG charts on host
  loopback.
- Subscription, shared allowance pool, credential, harness and model are
  separate. Shared pools are debited once.
- Durable queue, atomic per-window reservations, a forecast of your own demand,
  delayed-debit reconciliation, and a documented reason for every decision.
- v1 never pushes, opens PRs or merges. It saves findings, local patches, diffs
  and test results for review.

## Quick start

```sh
docker compose up -d --build
docker compose exec --user autoburn autoburn sh
```

Inside the container shell:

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

Dashboard: <http://127.0.0.1:8765/> · repository picker:
<http://127.0.0.1:8765/repos> · health:
<http://127.0.0.1:8765/healthz>.

The image ships OMP. Apply MAR's keys inside the container, then create an OMP
route and pick repositories in the browser:

```sh
umask 077
curl -fsSL "http://mar.nj02.gurov.us/config.sh?memory=on" | sh
autoburn account add omp --name omp-zai --pool zai \
  --model zai/glm-5.3-flash --models zai/glm-5.3-flash
autoburn enable --account omp-zai --yes
```

Keep `autoburn dry-run on` until you have chosen repositories and confirmed
the model is subscription-backed.

Credential-free tour (local Git fixture, simulated providers, virtual clock):

```sh
autoburn demo setup
autoburn demo run
autoburn serve
```

## Status

| Check | Result |
| --- | --- |
| Test suite | 41 passed (`python -m pytest`) |
| Demo | 17/17 scenarios pass, report at `/data/demo/report.md` |
| Compose build + health | verified locally |
| OMP config | MAR keys applied in the container; `omp usage` read for Z.ai |
| Live provider runs | **no model prompt sent**; no real allowance spent |

The scheduler case from the specification is asserted directly: 40 credits
left − 12 forecast − 5 reserve − 3 committed = 20 available; a 5-hour cap of
6 credits allows three 2-credit jobs now; 8 of 20 stay unused if only 6 more
credits fit; four 15-minute jobs before 18:00 UTC with a 10-minute margin must
start by 16:50 UTC.

## Integrations

| Integration | Usage interface | Execution | Live-tested |
| --- | --- | --- | --- |
| OpenCode Go | `GET /inference/go/v1/usage` | `opencode run` | no (endpoint existence verified: 401) |
| Command Code | interactive `/usage`; manual import | `cmd -p --output-format json` | no |
| Claude Code | status-line `rate_limits` collector | `claude -p` | no |
| Codex | app-server `account/rateLimits/read` | app-server JSON-RPC | no |
| Cursor / The X Subscription | dashboard; manual import | `grok -p` | no |
| Z.ai GLM Coding Plan | subscription page; manual import | Claude Code with Z.ai env | no |
| Google Gemini / Antigravity | interactive `/usage`; manual import | disabled (no documented headless route) | no |
| OMP 19.8.9 (MAR keys) | `omp usage --json --provider <id>` | `omp -p` | usage read in container; no model prompt |
| Simulator | deterministic meters | built in | yes |

Every real adapter is implemented against the documentation checked on
2026-12-22. Source URLs, auth, reset semantics, billing behavior and missing
pieces are in [docs/PROVIDERS.md](docs/PROVIDERS.md) and `/providers`. Do not
enable a real account until its subscription-only external setting is
confirmed; `autoburn enable` asks.

## Safety defaults

- Read-only GitHub credential; fine-grained read-only token recommended.
- Pin every workspace to an exact commit; remove repository-provided agent
  config and hooks; run approved checks with a scrubbed environment.
- Provider credentials stay in each account's private home; the browser never
  receives them. No Docker socket.
- No pushing, PR creation, merging, credit purchases, paid overages or account
  rotation.

## Docs

- [Setup and operations](docs/SETUP.md)
- [Provider matrix](docs/PROVIDERS.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Demo](docs/DEMO.md)
- [Implementation plan](PLAN.md)

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
python -m pytest -q
```

## Project memory

`.wolf/` tracks this project with the epicwolf shard protocol: append-only bug
shards, cerebrum, handoffs and milestones. Read `.wolf/SHARDS.md` before
changing it. `.claude/` is the agent wiring shipped by the template.
