"""Provider registry."""

from __future__ import annotations

from .base import Provider, ProviderUnavailable, store_key
from .claude import ClaudeProvider
from .codex import CodexProvider
from .command_code import CommandCodeProvider
from .cursor import CursorProvider
from .gemini import GeminiProvider
from .opencode import OpenCodeProvider
from .omp import OmpProvider
from .simulator import SimulatorProvider
from .zai import ZaiProvider

_PROVIDERS: dict[str, Provider] = {
    p.name: p
    for p in [
        SimulatorProvider(),
        OpenCodeProvider(),
        CommandCodeProvider(),
        ClaudeProvider(),
        CodexProvider(),
        CursorProvider(),
        ZaiProvider(),
        GeminiProvider(),
        OmpProvider(),
    ]
}

ALIASES = {
    "sim": "simulator",
    "commandcode": "command-code",
    "command_code": "command-code",
    "cmd": "command-code",
    "claude-code": "claude",
    "z.ai": "zai",
    "glm": "zai",
    "google": "gemini",
    "antigravity": "gemini",
    "grok": "cursor",
    "opencode-go": "opencode",
    "omp-harness": "omp",
}


def normalize(name: str) -> str:
    key = (name or "").strip().lower()
    return ALIASES.get(key, key)


def get_provider(name: str) -> Provider:
    key = normalize(name)
    if key not in _PROVIDERS:
        raise ProviderUnavailable(f"unknown provider {name!r}; choose one of: {', '.join(sorted(_PROVIDERS))}")
    return _PROVIDERS[key]


def providers() -> list[Provider]:
    return list(_PROVIDERS.values())


__all__ = ["Provider", "ProviderUnavailable", "get_provider", "providers", "normalize", "store_key"]
