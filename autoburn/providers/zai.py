"""Z.ai GLM Coding Plan: Claude Code harness; quota visible in the web console."""

from __future__ import annotations

from ..config import Settings
from .base import HarnessSpec, Provider, ProviderUnavailable, account_get, account_key

BASE_URL = "https://api.z.ai/api/anthropic"


class ZaiProvider(Provider):
    name = "zai"
    display = "Z.ai GLM Coding Plan"
    supports_usage = False
    supports_execution = True
    needs_fallback_confirmation = False
    usage_note = (
        "Z.ai shows the 5-hour and 7-day quota on the subscription page (z.ai > manage API key > "
        "subscription). No supported usage API is documented (checked 2026-12-22). All supported "
        "tools share one quota; import readings with `autoburn usage record`."
    )

    def read_usage(self, db, account, pool, windows, now, settings):
        raise ProviderUnavailable(self.usage_note)

    def build_harness(self, account, prompt, workspace, settings):
        key = account_key(account, required=True)
        model = account_get(account, "model") or "glm-5.4"
        argv = [
            "claude",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--max-turns",
            str(settings.max_turns),
            "--model",
            model,
        ]
        env = {
            "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_BASE_URL": BASE_URL,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }
        return HarnessSpec(argv=argv, env_extra=env, note="Claude Code pointed at the GLM Coding Plan")

    def login_argv(self, account, settings):
        return None

    def login_hint(self, account, settings):
        return (
            "Create a GLM Coding Plan key at https://z.ai/manage-apikey/apikey-list, then "
            "`autoburn account login zai-1 --key-stdin` (or omit --key-stdin to be prompted). "
            "The plan quota does not spend account balance in supported tools."
        )
