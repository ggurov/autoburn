# Provider matrix

Generated from `autoburn providers matrix`.

Checked **2026-12-22**. Only provider-supported paths are used; a key never
assumes subscription credits, and no integration enables paid overages.

## opencode — OpenCode Go / Go Plus

- **Source:** https://opencode.ai/console/go
- **Checked:** 2026-12-22
- **Auth:** OpenCode account with Go subscription; `/connect` in the CLI, or a Go API key (oc_sk_...) for usage reads
- **Usage scope:** GET https://opencode.ai/inference/go/v1/usage with the Go key; 401 confirmed unauthenticated. 5-hour limit = 20% of monthly allowance, weekly = 50% resets Monday 00:00 UTC, monthly resets on the billing cycle
- **Reset semantics:** Rolling 5-hour window starts at first use; weekly Monday 00:00 UTC; monthly billing cycle
- **Headless execution:** `opencode run --model <model> <prompt>` in the account home (OpenCode sends the session header Go requires)
- **Billing behavior:** Optional 'Use balance'/'Extra Usage' spends prepaid credit after the allowance; must be off
- **Tested status:** Endpoint existence verified (401); adapter implemented; live key not used
- **Still missing:** Live response schema confirmation; CLI flags for the installed OpenCode version

## command-code — Command Code Go/GOAT/Pro/Max

- **Source:** https://commandcode.ai/docs/headless and https://commandcode.ai/docs/resources/usage-limits
- **Checked:** 2026-12-22
- **Auth:** `cmd login` in the account home, or COMMAND_CODE_API_KEY
- **Usage scope:** `/usage` shows 5-hour, weekly and monthly credits interactively; Studio shows per-request usage. No documented machine-readable usage endpoint
- **Reset semantics:** Monthly included credits; rolling 5-hour and 7-day caps open on first request. Extra credits never count toward caps
- **Headless execution:** `cmd -p --output-format json --max-turns N`; headless defaults deny writes and shell, exit 8 on max turns, 10 on insufficient credits, 130 interrupted
- **Billing behavior:** When a window is hit, extra pay-as-you-go credits are spent first; do not buy credits
- **Tested status:** Harness implemented per docs; no live run
- **Still missing:** Machine-readable usage (manual import); live auth/JSON run

## claude — Claude Code with claude.ai Pro/Max/Ultra

- **Source:** https://code.claude.com/docs/en/statusline
- **Checked:** 2026-12-22
- **Auth:** claude.ai sign-in stored in the account home
- **Usage scope:** Status-line JSON exposes rate_limits.five_hour and rate_limits.seven_day (used_percentage, resets_at) only after an API response for Pro/Max/Ultra; autoburn installs a collector and reads what normal sessions record
- **Reset semantics:** Five-hour and seven-day windows; fields disappear once resets_at passes
- **Headless execution:** `claude -p --output-format json --max-turns N` with CLAUDE_CONFIG_DIR in the account home
- **Billing behavior:** claude.ai subscription plans stop at the limit; no automatic paid fallback
- **Tested status:** Collector, parser and harness implemented; no live run
- **Still missing:** Live login and headless run; readings require interactive sessions

## codex — Codex with ChatGPT plan

- **Source:** https://developers.openai.com/codex/app-server/
- **Checked:** 2026-12-22
- **Auth:** ChatGPT OAuth via `codex login` in the account home
- **Usage scope:** app-server `account/read`, `account/rateLimits/read` (legacy rateLimits plus rateLimitsByLimitId, deduplicated), `account/rateLimits/updated`, `account/usage/read`
- **Reset semantics:** Primary/secondary windows with windowDurationMins and resetsAt (5-hour and weekly)
- **Headless execution:** app-server JSON-RPC: initialize, thread/start, turn/start, turn/completed (the docs recommend the Codex SDK for automation)
- **Billing behavior:** ChatGPT rate limits; do not consume earned reset credits
- **Tested status:** JSON-RPC reader and turn runner implemented; no live run
- **Still missing:** Live login and app-server version differences

## cursor — Cursor / The X Subscription

- **Source:** https://cursor.com/help/models-and-usage/usage-limits and https://docs.grok.com/build/overview
- **Checked:** 2026-12-22
- **Auth:** Grok Build sign-in (`grok login --device-auth`) in the account home, or XAI_API_KEY
- **Usage scope:** One weekly first-party pool shared across Grok Build, Cursor and Grok apps; usage shown at https://grok.com/dashboard/usage. No documented usage API
- **Reset semantics:** Weekly pool; prepaid credit does not reset
- **Headless execution:** `grok -p "..." --output-format streaming-json` (Grok Build documented headless mode)
- **Billing behavior:** After the weekly pool, prepaid credit can continue; do not add credit
- **Tested status:** Harness implemented from docs; usage manual; no live run
- **Still missing:** Machine-readable usage; live model flag verification

## zai — Z.ai GLM Coding Plan

- **Source:** https://docs.z.ai/devpack/faq and https://docs.z.ai/devpack/tool/claude
- **Checked:** 2026-12-22
- **Auth:** Coding Plan API key; Claude Code pointed at ANTHROPIC_BASE_URL=https://api.z.ai/api/anthropic
- **Usage scope:** 5-hour and weekly quota shared by all supported tools; shown on the subscription page. No supported usage API
- **Reset semantics:** 5-hour cycle and 7-day cycle starting from purchase
- **Headless execution:** Claude Code `claude -p` with the GLM environment variables
- **Billing behavior:** Supported tools use plan quota only; they do not deduct account balance
- **Tested status:** Harness implemented from docs; usage manual; no live run
- **Still missing:** Machine-readable usage; live run

## gemini — Google Gemini / Antigravity

- **Source:** https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals
- **Checked:** 2026-12-22
- **Auth:** Consumer Gemini Code Assist sign-in and Gemini CLI stopped on 2026-06-18; Antigravity uses Google sign-in
- **Usage scope:** Antigravity `/usage` is interactive; AI-credit plans and rate limits are documented but no usage API was found
- **Reset semantics:** Per Antigravity plan; not exposed to automation
- **Headless execution:** No documented subscription-only headless path found in the Antigravity CLI docs on the checked date
- **Billing behavior:** AI credits/plan quotas; no verified automation path
- **Tested status:** Monitoring and simulation only; dispatch disabled
- **Still missing:** A documented headless mode and usage interface; live entitlement check

## omp — OMP harness with MAR-exported keys

- **Source:** http://mar.nj02.gurov.us/config.sh and https://omp.sh
- **Checked:** 2026-12-22
- **Auth:** MAR writes provider keys, OAuth tokens, models.yml and config.yml into the persistent OMP agent dir; OMP reads them directly
- **Usage scope:** `omp usage --json --provider <id>`; autoburn filters the report by the account's model prefix and stores each native window (5h, weekly, monthly) in its own unit
- **Reset semantics:** Provider-reported window resetsAt values; no conversion or shared-window arithmetic
- **Headless execution:** `omp -p --no-session --approval-mode yolo --model provider/model <prompt>` with PI_CODING_AGENT_DIR under /data
- **Billing behavior:** The selected model and MAR key determine spend; a metered API key spends API billing. Enable only a subscription-backed model with paid fallback disabled
- **Tested status:** OMP 19.8.9 installed in the image; MAR config applied inside the container; `omp usage --json --provider zai` confirmed; no model prompt sent
- **Still missing:** Live headless run with a real model; the UI keeps dispatch in dry-run until explicitly enabled

## simulator — Local deterministic simulator

- **Source:** autoburn://demo
- **Checked:** 2026-12-22
- **Auth:** None
- **Usage scope:** Deterministic meters with configurable interactive burn, resets and charges
- **Reset semantics:** Same window model as real providers; accelerated clock in the demo
- **Headless execution:** Built in; writes a fixture fix, regression test and findings JSON
- **Billing behavior:** None
- **Tested status:** Used by the test suite and demo
- **Still missing:** Nothing

