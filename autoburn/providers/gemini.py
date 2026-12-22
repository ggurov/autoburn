"""Google Gemini / Antigravity: monitoring and simulation only.

Gemini Code Assist consumer sign-in (individuals, Google AI Pro, Google AI
Ultra) and Gemini CLI stopped serving requests on 2026-06-18; consumers move to
Antigravity. Antigravity exposes model quotas through an interactive /usage
command and AI-credit plans, but no documented headless print mode or usage API
was found on 2026-12-22, so this adapter never dispatches.
"""

from __future__ import annotations

from ..config import Settings
from .base import Provider, ProviderUnavailable

SOURCE = "https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals"


class GeminiProvider(Provider):
    name = "gemini"
    display = "Google Gemini / Antigravity"
    supports_usage = False
    supports_execution = False
    needs_fallback_confirmation = False
    usage_note = (
        "Gemini Code Assist consumer login and Gemini CLI stopped on 2026-06-18. Antigravity "
        "shows quotas interactively (/usage); no documented headless execution or usage API. "
        "This account is monitor/simulate only; import readings with `autoburn usage record`."
    )

    def read_usage(self, db, account, pool, windows, now, settings):
        raise ProviderUnavailable(self.usage_note)

    def build_harness(self, account, prompt, workspace, settings):
        raise ProviderUnavailable(self.usage_note + " No subscription-only execution route is verified.")

    def login_argv(self, account, settings):
        return None

    def login_hint(self, account, settings):
        return (
            "Antigravity CLI is interactive-only for quota here; sign in through its own app/CLI, "
            "then import a reading with `autoburn usage record` and keep execution disabled. "
            f"Deprecation source: {SOURCE}"
        )
