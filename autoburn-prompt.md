# Build autoburn

Build a working, self-hosted application called `autoburn`. I pay for multiple LLM subscriptions. I want to turn the included allowance I would otherwise lose at reset into useful, reviewable work on my GitHub repositories. My interactive work comes first. Optimize for accepted findings and patches per cycle. Leave capacity unused when there is no worthwhile work.

Inspect the repository and follow its conventions. If empty, initialize the project. Write a short implementation plan, then implement, test and document the application. Continue through the provider integrations. Deliver runnable software.

## The experience I want

Run one Linux container with Docker Compose on Linux, WSL2 or Docker Desktop. Keep the setup small. For a new project, prefer Python, FastAPI, SQLite in WAL mode, server-rendered HTML and locally bundled charts. Use one scheduler and a durable job queue. No external database or hosted control plane.

Make this workflow real. These are commands to implement.

```sh
docker compose up -d --build
docker compose exec --user autoburn autoburn sh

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

Let me use a native coding CLI or harness inside the container as that same non-root user. Give each account its own persistent home, login and model configuration. Provide an account-scoped shell for interactive setup. Detect supported models where possible and let me edit an allowlist. Support device login, native login or secure key entry as appropriate. Keep state, prompts, credentials and artifacts across container upgrades. Provide an editable example config for all eight subscriptions, with secret references only.

## Connect my subscriptions

Target two Command Code accounts and one each for OpenCode, Claude, Codex, Cursor, Z.ai and Google Gemini. Model the subscription, its shared allowance pools, credentials, execution harness and model separately. Two logins can be independent. Several models or harnesses can draw from one pool. Never count that pool twice. Let me specify which accounts and models may see each repository.

Implement separate interfaces for reading usage and running jobs. Check current official documentation and supported automation for the exact plan. Record the source URL, date checked, auth method, usage scope, reset semantics, headless execution path, billing behavior and tested status in a provider matrix. Implement every supported path. State precisely what is missing on partial integrations and continue with the others.

Start with a deterministic simulator and one real end-to-end adapter. OpenCode Go is a good first candidate if that is the configured plan. Use these starting points and recheck them during implementation.

| Integration | What to verify |
| --- | --- |
| [OpenCode Go](https://opencode.ai/docs/console/go) | Poll `GET https://opencode.ai/inference/go/v1/usage` with the Go key. Handle rolling, weekly and monthly meters. Check the Go model route and the paid “Use balance” setting. |
| [Command Code usage](https://commandcode.ai/docs/resources/usage-limits) and [headless mode](https://commandcode.ai/docs/headless) | Investigate machine-readable equivalents of `/usage`. Test `cmd -p` with JSON output. Distinguish monthly included credits, pacing limits and extra credits. |
| [Codex](https://developers.openai.com/codex/app-server/) | Check the signed-in account, `account/rateLimits/read` and update notifications. Deduplicate the legacy and per-limit views. |
| [Claude Code](https://code.claude.com/docs/en/statusline) | Evaluate status-line rate limit fields. Check whether fresh readings and unattended execution are available under the configured plan. |
| [Z.ai](https://docs.z.ai/devpack/faq) | Verify the supported coding tool, plan endpoint and shared quota. |
| [Google Gemini](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals) and Cursor | Identify the current client, plan entitlement and supported subscription usage interface for each account. |

Use provider-supported authentication and interfaces. Never assume an API key spends subscription credits. Do not enable paid overages, buy credits, switch to metered API billing or rotate accounts to evade limits. Require an explicit per-account opt-in and a verified subscription-only execution route. If a plan requires disabling paid fallback externally, document the setting and require confirmation before enabling. If billing or quota remains uncertain, provide monitoring and simulation with an explanation. Never send a model prompt just to check usage.

## Decide when to work

1. Poll on a configurable interval with jitter, backoff and respect for provider limits. Refresh before dispatch and after completion. Persist timestamped UTC snapshots per account, pool and window. Store native units, used, remaining, limit, reset or replenishment schedule, source, freshness and precision. Preserve unknown values. Label provider readings, local estimates and manual imports distinctly.
2. Separate genuinely expiring allowance from short-term pacing caps, rolling replenishment and carryover balances. A five-hour cap reopening does not by itself mean monthly credits expire. Never add overlapping percentages or convert percentages to tokens without a defensible conversion.
3. Forecast my normal demand through each reset from recent usage, excluding attributable autoburn work. Account for activity outside the container, delayed reporting and rounding. Use conservative configurable defaults during cold start. Show the assumptions and uncertainty.
4. For each applicable window in its own units compute `headroom = max(0, remaining - forecast_user_demand - reserve - outstanding_commitments)`. Count each debit once. Track reservations until reconciled. A job must fit every relevant window, including shared and model-specific limits. Default to a configurable 5% reserve.
5. Estimate job cost and duration from prior runs by task, model and repository. Compute the latest safe start by working backward from expiry, including scheduling margin, limited concurrency and expected waits for shorter windows. Start early enough to use several windows if needed. Replan after each reading. Prefer high-priority work that fits, then the earliest expiring eligible pool. Avoid starving other repositories.
6. Reserve capacity atomically before dispatch. Default to one job per pool. Bound turns, runtime and usage where supported. Pause on stale or conflicting data, unexpected foreground usage, auth failure or rate limits. Stop before reset and require a fresh reading for the new cycle. Provide global and per-account pause, resume, cancel and dry-run controls.

**Test the scheduler with this case**

A monthly pool has 40 credits left, with 12 forecast for me, 5 reserved and 3 committed. That leaves 20 for new work. A five-hour cap permits only 6 more now. With jobs costing 2 credits each, schedule at most three now and reconsider the other seven after replenishment. If only one more window remains and it allows 6 credits, show that 8 of the 20 available credits will go unused. If my usage rises, shrink the plan immediately.

Also test a single unconstrained window expiring at 18:00 UTC. If four sequential jobs take 15 minutes each and the safety margin is 10 minutes, the dashboard should recommend starting by 16:50 UTC.

## Turn capacity into useful work

- Support a prioritized local backlog, optional labeled GitHub issues and recurring Markdown prompts per repository. Run idle prompts only after explicit tasks. Include prompts for reviewing changes since the last reviewed commit, finding missing regression tests and checking documentation against code.
- Deduplicate by repository, commit, task, scope and prompt version. Skip unchanged work unless explicitly requested. Reject empty churn. A review may legitimately produce zero findings.
- Use a read-only GitHub credential by default and pin a clean workspace to a commit. Keep credentials out of clone URLs, logs, prompts and artifacts. Treat repository files and issue text as untrusted. Keep provider credentials isolated from project commands. Disable repository hooks and automatic tool loading. Run only approved checks in an isolated environment without secrets. Never mount the Docker socket.
- Default to reports and local patches. Never push, open PRs or merge automatically in v1. Save the account, model, SHA, task, prompt version, timestamps, usage deltas, redacted output, diff and test results. Recover interrupted jobs without blindly rerunning a potentially billed request.
- Flag a finding for review when it gives file and line evidence, impact and a reproducible example or actionable fix. Distinguish passing, failing and unrun checks. Let me accept, dismiss or mark duplicates. Track accepted work per subscription and cycle.

Include this starter idle prompt as an editable file.

> Review the diff since the last successful review. Find at most three concrete regressions introduced by these changes. For each, identify the file and line, the input or state that triggers it, expected and actual behavior, and a minimal regression test. Skip style preferences and previously reported findings. If there is insufficient evidence, return an empty findings list.

## Minimal dashboard and delivery

Publish the dashboard on host loopback by default. Show a row per subscription with usage charts, actual versus forecast consumption, reset countdowns, reserve, projected waste, next start time and the reason for working or waiting. Show queued, active and completed tasks. Let me inspect findings, diffs and test output. Keep credentials out of the browser.

Ship the Dockerfile, Compose file, health check, migrations, example config, starter prompts, provider matrix, setup guide and tests. Include a credential-free demo with a local Git fixture, simulated providers and an accelerated clock. Demonstrate a reset, two independent accounts, shared caps, an interactive usage spike, an interrupted run and a reviewable result.

Test stale readings, delayed debits, duplicate dispatch, blocked paid fallback, overlapping windows, restart recovery and an empty backlog. Run the tests and smoke-test Compose where available. Report exact startup commands, what passed, what was simulated and which integrations still need live credentials. Never spend real allowance during development without explicit authorization.
