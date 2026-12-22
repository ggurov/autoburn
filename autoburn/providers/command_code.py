"""Command Code: headless ``cmd -p`` execution; usage remains interactive."""

from __future__ import annotations

from ..config import Settings
from .base import HarnessSpec, Provider, ProviderUnavailable, account_get, account_key


class CommandCodeProvider(Provider):
    name = "command-code"
    display = "Command Code"
    supports_usage = False
    supports_execution = True
    needs_fallback_confirmation = True
    fallback_setting = (
        "Command Code: never buy extra credits and keep the balance at zero for these accounts. "
        "A request over a window would otherwise spend extra pay-as-you-go credits first."
    )
    usage_note = (
        "Command Code exposes `/usage` interactively and per-request usage in Studio; no "
        "machine-readable usage endpoint is documented (checked 2026-12-22). "
        "Write readings with `autoburn usage record` or rely on local estimates."
    )

    def read_usage(self, db, account, pool, windows, now, settings):
        raise ProviderUnavailable(self.usage_note)

    def build_harness(self, account, prompt, workspace, settings):
        argv = ["cmd", "-p", "--output-format", "json", "--max-turns", str(settings.max_turns)]
        if account_get(account, "trusted_tools"):
            # Headless defaults deny writes and shell; only an explicit per-account
            # trust setting widens that.
            argv.append("--yolo")
        argv.append(prompt)
        env = {}
        key = account_key(account)
        if key:
            env["COMMAND_CODE_API_KEY"] = key
        return HarnessSpec(
            argv=argv,
            env_extra=env,
            note="headless default blocks file writes and shell commands",
        )

    def login_argv(self, account, settings):
        return ["cmd", "login"]
