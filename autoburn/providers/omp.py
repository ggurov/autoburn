"""OMP harness backed by the MAR-managed credential set.

OMP is not a subscription itself: one OMP install holds the keys for every
provider MAR exported. An autoburn account therefore represents one
subscription *route* through OMP, for example model ``zai/glm-5.3-flash`` or
``opencode/...``. Usage is read from ``omp usage --json`` and filtered to the
provider implied by the model reference; execution uses ``omp -p`` with the
persistent agent directory under ``/data``.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime

from ..config import Settings
from ..db import DB
from .base import (
    HarnessSpec,
    Provider,
    ProviderUnavailable,
    UsageMeter,
    account_get,
    base_env,
    parse_reset,
)

# Model prefix -> OMP usage report provider id.
MODEL_PROVIDERS = {
    "anthropic": "anthropic",
    "claude": "anthropic",
    "openai-codex": "openai-codex",
    "codex": "openai-codex",
    "opencode": "opencode-go",
    "opencode-go": "opencode-go",
    "command-code": "commandcode",
    "commandcode": "commandcode",
    "cursor": "cursor",
    "zai": "zai",
    "z-ai": "commandcode",
    "gemini": "google",
    "google": "google",
    "github-copilot": "github-copilot",
    "copilot": "github-copilot",
    "openrouter": "openrouter",
    "cline": "cline",
    "tokenpool": "tokenpool",
}

_CACHE_TTL_SECONDS = 60.0
_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}


def model_provider(model: str) -> str:
    prefix = (model or "").split("/", 1)[0].strip().lower()
    if not prefix:
        raise ProviderUnavailable("OMP account has no model; use provider/model")
    return MODEL_PROVIDERS.get(prefix, prefix)


def _normalize_kind(window_id, label: str) -> str:
    text = " ".join(str(part) for part in (window_id, label) if part).lower()
    if "5h" in text or "5 hour" in text or "five hour" in text:
        return "5h"
    if "7d" in text or "1w" in text or "week" in text:
        return "weekly"
    if "month" in text:
        return "monthly"
    if "day" in text or "24h" in text:
        return "daily"
    return str(window_id or "window").strip().lower().replace(" ", "_") or "window"


def _numeric(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_usage(payload: dict, provider_id: str) -> list[UsageMeter]:
    reports = payload.get("reports") if isinstance(payload, dict) else None
    if not isinstance(reports, list):
        raise ProviderUnavailable("OMP usage output has no reports list")
    report = next(
        (item for item in reports if isinstance(item, dict) and item.get("provider") == provider_id),
        None,
    )
    if report is None:
        seen = ", ".join(
            str(item.get("provider")) for item in reports if isinstance(item, dict) and item.get("provider")
        )
        raise ProviderUnavailable(
            f"OMP has no usage report for {provider_id!r}; configured: {seen or 'none'}"
        )

    meters: dict[str, UsageMeter] = {}
    for limit in report.get("limits") or []:
        if not isinstance(limit, dict):
            continue
        window = limit.get("window") if isinstance(limit.get("window"), dict) else {}
        if not window:
            # A balance without a window never expires and is not headroom.
            continue
        kind = _normalize_kind(window.get("id"), str(limit.get("label") or ""))
        amount = limit.get("amount") if isinstance(limit.get("amount"), dict) else {}
        unit = str(amount.get("unit") or "percent")
        used = _numeric(amount.get("used"))
        limit_amount = _numeric(amount.get("limit"))
        remaining = _numeric(amount.get("remaining"))
        used_fraction = _numeric(amount.get("usedFraction"))
        remaining_fraction = _numeric(amount.get("remainingFraction"))

        if unit == "percent":
            limit_amount = 100.0 if limit_amount is None else limit_amount
            if used is None and used_fraction is not None:
                used = used_fraction * limit_amount
            if remaining is None and remaining_fraction is not None:
                remaining = remaining_fraction * limit_amount
        if used is None and limit_amount is not None and remaining is not None:
            used = max(0.0, limit_amount - remaining)
        if remaining is None and limit_amount is not None and used is not None:
            remaining = max(0.0, limit_amount - used)
        if limit_amount is None and remaining is None and used is None:
            continue

        reset_at = parse_reset(
            window.get("resetsAt")
            or window.get("resetAt")
            or limit.get("resetsAt")
            or limit.get("resetAt")
        )
        meter = UsageMeter(
            kind=kind,
            unit=unit,
            used=used,
            remaining=remaining,
            limit=limit_amount,
            reset_at=reset_at,
            precision="provider",
            raw={
                "provider": provider_id,
                "limit": limit.get("id"),
                "status": limit.get("status"),
            },
        )
        current = meters.get(kind)
        if current is None or _pressure(meter) > _pressure(current):
            meters[kind] = meter
    if not meters:
        raise ProviderUnavailable(f"OMP reported no usable allowance windows for {provider_id}")
    return list(meters.values())


def _pressure(meter: UsageMeter) -> float:
    if meter.limit and meter.remaining is not None:
        return 1.0 - (meter.remaining / meter.limit)
    return 0.0


def _run_usage(settings: Settings, account, provider_id: str) -> dict:
    agent_dir = settings.omp_agent_dir
    if not agent_dir.exists():
        raise ProviderUnavailable(
            f"OMP is not configured at {agent_dir}; run the MAR config script in the container"
        )
    key = (str(agent_dir), provider_id)
    cached = _CACHE.get(key)
    now = time.monotonic()
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return cached[1]
    env = base_env(account, settings)
    env["PI_CODING_AGENT_DIR"] = str(agent_dir)
    try:
        proc = subprocess.run(
            ["omp", "usage", "--json", "--provider", provider_id],
            cwd=str(agent_dir),
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
    except FileNotFoundError as exc:
        raise ProviderUnavailable("OMP binary not found in the container") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProviderUnavailable("OMP usage check timed out") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise ProviderUnavailable(
            f"OMP usage exited {proc.returncode}: {detail[-1][:300] if detail else 'no output'}"
        )
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ProviderUnavailable("OMP usage returned non-JSON output") from exc
    if not isinstance(payload, dict):
        raise ProviderUnavailable("OMP usage returned an unexpected payload")
    _CACHE[key] = (now, payload)
    return payload


class OmpProvider(Provider):
    name = "omp"
    display = "OMP harness (MAR keys)"
    supports_usage = True
    supports_execution = True
    needs_fallback_confirmation = True
    fallback_setting = (
        "OMP routes to the exact model you choose and can use any key MAR exported, "
        "including metered API keys. Confirm the selected model is subscription-backed and "
        "that the provider's paid fallback is disabled before enabling this account."
    )
    usage_note = "run `omp usage --json --provider <id>` with the MAR-managed OMP config"

    def read_usage(self, db: DB, account, pool, windows, now: datetime, settings: Settings):
        provider_id = model_provider(account_get(account, "model") or "")
        payload = _run_usage(settings, account, provider_id)
        return _parse_usage(payload, provider_id)

    def build_harness(self, account, prompt: str, workspace, settings: Settings) -> HarnessSpec:
        model = str(account_get(account, "model") or "").strip()
        if "/" not in model:
            raise ProviderUnavailable("OMP account model must be provider/model")
        env = {"PI_CODING_AGENT_DIR": str(settings.omp_agent_dir)}
        # Non-interactive coding needs tool approvals; the repository is pinned
        # and repository-provided agent config was removed by the runner.
        argv = [
            "omp",
            "-p",
            "--no-session",
            "--no-title",
            "--approval-mode",
            "yolo",
            "--model",
            model,
            prompt,
        ]
        return HarnessSpec(
            argv=argv,
            env_extra=env,
            note=f"OMP harness with model {model}; keys come from the MAR-managed agent dir",
        )

    def login_hint(self, account, settings: Settings) -> str:
        return (
            "OMP keys are configured by MAR; use `autoburn shell --account <name>` "
            "to run `omp` interactively or re-run the MAR config script."
        )
