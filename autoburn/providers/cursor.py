"""Cursor / The X Subscription: Grok Build headless; usage dashboard only."""

from __future__ import annotations

from ..config import Settings
from .base import HarnessSpec, Provider, ProviderUnavailable, account_get, account_key


class CursorProvider(Provider):
    name = "cursor"
    display = "Cursor (The X Subscription)"
    supports_usage = False
    supports_execution = True
    needs_fallback_confirmation = True
    fallback_setting = (
        "The X Subscription: do not add prepaid credit for these accounts. When the weekly "
        "pool is exhausted, jobs must stop instead of continuing from prepaid credit."
    )
    usage_note = (
        "Cursor/The X Subscription usage is shown at https://grok.com/dashboard/usage; no "
        "documented machine-readable usage interface was found (checked 2026-12-22). "
        "Import readings with `autoburn usage record`."
    )

    def read_usage(self, db, account, pool, windows, now, settings):
        raise ProviderUnavailable(self.usage_note)

    def build_harness(self, account, prompt, workspace, settings):
        model = account_get(account, "model")
        template = account_get(account, "exec_template")
        if template:
            argv = [part.replace("{model}", model or "").replace("{prompt}", prompt) for part in template.split("\x00")]
        else:
            argv = ["grok", "-p", prompt, "--output-format", "streaming-json"]
            if model:
                argv += ["--model", model]
        env = {}
        key = account_key(account)
        if key:
            env["XAI_API_KEY"] = key
        return HarnessSpec(argv=argv, env_extra=env, note="Grok Build TUI headless mode")

    def login_argv(self, account, settings):
        return ["grok", "login", "--device-auth"]
