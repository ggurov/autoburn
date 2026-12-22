"""Provider matrix: what was checked, when, and what remains missing."""

from __future__ import annotations

CHECKED = "2026-12-22"

MATRIX = [
    {
        "id": "opencode",
        "plan": "OpenCode Go / Go Plus",
        "source": "https://opencode.ai/console/go",
        "auth": "OpenCode account with Go subscription; `/connect` in the CLI, or a Go API key (oc_sk_...) for usage reads",
        "usage": "GET https://opencode.ai/inference/go/v1/usage with the Go key; 401 confirmed unauthenticated. 5-hour limit = 20% of monthly allowance, weekly = 50% resets Monday 00:00 UTC, monthly resets on the billing cycle",
        "reset": "Rolling 5-hour window starts at first use; weekly Monday 00:00 UTC; monthly billing cycle",
        "headless": "`opencode run --model <model> <prompt>` in the account home (OpenCode sends the session header Go requires)",
        "billing": "Optional 'Use balance'/'Extra Usage' spends prepaid credit after the allowance; must be off",
        "tested": "Endpoint existence verified (401); adapter implemented; live key not used",
        "missing": "Live response schema confirmation; CLI flags for the installed OpenCode version",
    },
    {
        "id": "command-code",
        "plan": "Command Code Go/GOAT/Pro/Max",
        "source": "https://commandcode.ai/docs/headless and https://commandcode.ai/docs/resources/usage-limits",
        "auth": "`cmd login` in the account home, or COMMAND_CODE_API_KEY",
        "usage": "`/usage` shows 5-hour, weekly and monthly credits interactively; Studio shows per-request usage. No documented machine-readable usage endpoint",
        "reset": "Monthly included credits; rolling 5-hour and 7-day caps open on first request. Extra credits never count toward caps",
        "headless": "`cmd -p --output-format json --max-turns N`; headless defaults deny writes and shell, exit 8 on max turns, 10 on insufficient credits, 130 interrupted",
        "billing": "When a window is hit, extra pay-as-you-go credits are spent first; do not buy credits",
        "tested": "Harness implemented per docs; no live run",
        "missing": "Machine-readable usage (manual import); live auth/JSON run",
    },
    {
        "id": "claude",
        "plan": "Claude Code with claude.ai Pro/Max/Ultra",
        "source": "https://code.claude.com/docs/en/statusline",
        "auth": "claude.ai sign-in stored in the account home",
        "usage": "Status-line JSON exposes rate_limits.five_hour and rate_limits.seven_day (used_percentage, resets_at) only after an API response for Pro/Max/Ultra; autoburn installs a collector and reads what normal sessions record",
        "reset": "Five-hour and seven-day windows; fields disappear once resets_at passes",
        "headless": "`claude -p --output-format json --max-turns N` with CLAUDE_CONFIG_DIR in the account home",
        "billing": "claude.ai subscription plans stop at the limit; no automatic paid fallback",
        "tested": "Collector, parser and harness implemented; no live run",
        "missing": "Live login and headless run; readings require interactive sessions",
    },
    {
        "id": "codex",
        "plan": "Codex with ChatGPT plan",
        "source": "https://developers.openai.com/codex/app-server/",
        "auth": "ChatGPT OAuth via `codex login` in the account home",
        "usage": "app-server `account/read`, `account/rateLimits/read` (legacy rateLimits plus rateLimitsByLimitId, deduplicated), `account/rateLimits/updated`, `account/usage/read`",
        "reset": "Primary/secondary windows with windowDurationMins and resetsAt (5-hour and weekly)",
        "headless": "app-server JSON-RPC: initialize, thread/start, turn/start, turn/completed (the docs recommend the Codex SDK for automation)",
        "billing": "ChatGPT rate limits; do not consume earned reset credits",
        "tested": "JSON-RPC reader and turn runner implemented; no live run",
        "missing": "Live login and app-server version differences",
    },
    {
        "id": "cursor",
        "plan": "Cursor / The X Subscription",
        "source": "https://cursor.com/help/models-and-usage/usage-limits and https://docs.grok.com/build/overview",
        "auth": "Grok Build sign-in (`grok login --device-auth`) in the account home, or XAI_API_KEY",
        "usage": "One weekly first-party pool shared across Grok Build, Cursor and Grok apps; usage shown at https://grok.com/dashboard/usage. No documented usage API",
        "reset": "Weekly pool; prepaid credit does not reset",
        "headless": "`grok -p \"...\" --output-format streaming-json` (Grok Build documented headless mode)",
        "billing": "After the weekly pool, prepaid credit can continue; do not add credit",
        "tested": "Harness implemented from docs; usage manual; no live run",
        "missing": "Machine-readable usage; live model flag verification",
    },
    {
        "id": "zai",
        "plan": "Z.ai GLM Coding Plan",
        "source": "https://docs.z.ai/devpack/faq and https://docs.z.ai/devpack/tool/claude",
        "auth": "Coding Plan API key; Claude Code pointed at ANTHROPIC_BASE_URL=https://api.z.ai/api/anthropic",
        "usage": "5-hour and weekly quota shared by all supported tools; shown on the subscription page. No supported usage API",
        "reset": "5-hour cycle and 7-day cycle starting from purchase",
        "headless": "Claude Code `claude -p` with the GLM environment variables",
        "billing": "Supported tools use plan quota only; they do not deduct account balance",
        "tested": "Harness implemented from docs; usage manual; no live run",
        "missing": "Machine-readable usage; live run",
    },
    {
        "id": "gemini",
        "plan": "Google Gemini / Antigravity",
        "source": "https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals",
        "auth": "Consumer Gemini Code Assist sign-in and Gemini CLI stopped on 2026-06-18; Antigravity uses Google sign-in",
        "usage": "Antigravity `/usage` is interactive; AI-credit plans and rate limits are documented but no usage API was found",
        "reset": "Per Antigravity plan; not exposed to automation",
        "headless": "No documented subscription-only headless path found in the Antigravity CLI docs on the checked date",
        "billing": "AI credits/plan quotas; no verified automation path",
        "tested": "Monitoring and simulation only; dispatch disabled",
        "missing": "A documented headless mode and usage interface; live entitlement check",
    },
    {
        "id": "omp",
        "plan": "OMP harness with MAR-exported keys",
        "source": "http://mar.nj02.gurov.us/config.sh and https://omp.sh",
        "auth": "MAR writes provider keys, OAuth tokens, models.yml and config.yml into the persistent OMP agent dir; OMP reads them directly",
        "usage": "`omp usage --json --provider <id>`; autoburn filters the report by the account's model prefix and stores each native window (5h, weekly, monthly) in its own unit",
        "reset": "Provider-reported window resetsAt values; no conversion or shared-window arithmetic",
        "headless": "`omp -p --no-session --approval-mode yolo --model provider/model <prompt>` with PI_CODING_AGENT_DIR under /data",
        "billing": "The selected model and MAR key determine spend; a metered API key spends API billing. Enable only a subscription-backed model with paid fallback disabled",
        "tested": "OMP 19.8.9 installed in the image; MAR config applied inside the container; `omp usage --json --provider zai` confirmed; no model prompt sent",
        "missing": "Live headless run with a real model; the UI keeps dispatch in dry-run until explicitly enabled",
    },
    {
        "id": "simulator",
        "plan": "Local deterministic simulator",
        "source": "autoburn://demo",
        "auth": "None",
        "usage": "Deterministic meters with configurable interactive burn, resets and charges",
        "reset": "Same window model as real providers; accelerated clock in the demo",
        "headless": "Built in; writes a fixture fix, regression test and findings JSON",
        "billing": "None",
        "tested": "Used by the test suite and demo",
        "missing": "Nothing",
    },
]


def entry(provider_id: str) -> dict | None:
    for row in MATRIX:
        if row["id"] == provider_id:
            return row
    return None


def render_markdown() -> str:
    lines = [
        "# Provider matrix",
        "",
        f"Checked **{CHECKED}**. Only provider-supported paths are used; a key never",
        "assumes subscription credits, and no integration enables paid overages.",
        "",
    ]
    for row in MATRIX:
        lines += [
            f"## {row['id']} — {row['plan']}",
            "",
            f"- **Source:** {row['source']}",
            f"- **Checked:** {CHECKED}",
            f"- **Auth:** {row['auth']}",
            f"- **Usage scope:** {row['usage']}",
            f"- **Reset semantics:** {row['reset']}",
            f"- **Headless execution:** {row['headless']}",
            f"- **Billing behavior:** {row['billing']}",
            f"- **Tested status:** {row['tested']}",
            f"- **Still missing:** {row['missing']}",
            "",
        ]
    return "\n".join(lines)
