"""OpenCode Go: usage endpoint plus OpenCode CLI execution."""

from __future__ import annotations

import json
from datetime import datetime

import httpx

from ..config import Settings
from ..db import DB
from .base import HarnessSpec, Provider, ProviderUnavailable, UsageMeter, account_get, account_key, first_of, parse_reset

USAGE_URL = "https://opencode.ai/inference/go/v1/usage"


def _kind_from(context: str, payload: dict) -> str | None:
    text = " ".join(
        str(value)
        for value in [
            context,
            payload.get("kind"),
            payload.get("window"),
            payload.get("period"),
            payload.get("name"),
            payload.get("meter"),
            payload.get("limit_id"),
            payload.get("limitId"),
        ]
        if value
    ).lower()
    if any(token in text for token in ("5h", "5-hour", "5 hour", "five_hour", "five-hour", "rolling", "session")):
        return "5h"
    if any(token in text for token in ("week", "7d", "seven_day", "seven-day")):
        return "weekly"
    if any(token in text for token in ("month", "30d", "billing")):
        return "monthly"
    return None


def _parse_payload(payload) -> list[UsageMeter]:
    candidates: list[tuple[str, dict]] = []

    def walk(node, context: str = ""):
        if isinstance(node, dict):
            numeric = any(
                isinstance(node.get(key), (int, float))
                for key in (
                    "used", "consumed", "usage", "used_amount", "remaining", "left",
                    "available", "limit", "limit_amount", "total", "allowance",
                    "cap", "used_percent", "used_percentage", "usedPercentage", "percent",
                    "percentage", "used_pct", "remaining_percent",
                )
            )
            if numeric:
                candidates.append((context, node))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value, f"{context}/{key}")
        elif isinstance(node, list):
            for item in node:
                walk(item, context)

    walk(payload)
    meters: dict[str, UsageMeter] = {}
    for context, item in candidates:
        kind = _kind_from(context, item)
        if kind is None:
            kind = _kind_from("", item)
        if kind is None:
            continue
        unit = str(item.get("unit") or "").lower()
        limit = first_of(item, ["limit", "limit_amount", "total", "allowance", "cap", "included"])
        used = first_of(item, ["used", "consumed", "usage", "used_amount"])
        remaining = first_of(item, ["remaining", "left", "available"])
        percent_value = first_of(
            item, ["used_percent", "used_percentage", "usedPercentage", "percent", "percentage", "used_pct"]
        )
        if percent_value is not None:
            unit = "percent"
            used = float(percent_value)
            limit = float(limit or 100)
            remaining = max(0.0, float(limit) - float(used))
        elif limit is not None:
            limit = float(limit)
            if remaining is not None:
                remaining = float(remaining)
                used = limit - remaining if used is None else float(used)
            elif used is not None:
                used = float(used)
                remaining = max(0.0, limit - used)
        elif remaining is not None:
            remaining = float(remaining)
        else:
            continue
        reset_at = parse_reset(
            first_of(item, ["resets_at", "reset_at", "reset", "next_reset", "resetsAt", "resetAt"])
        )
        meter = UsageMeter(
            kind=kind,
            unit=unit or "credits",
            used=used,
            remaining=remaining,
            limit=limit,
            reset_at=reset_at,
            precision=str(item.get("precision") or "provider"),
            raw={"context": context, "keys": sorted(item.keys())},
        )
        # Prefer the reading with the most information for a given kind.
        current = meters.get(kind)
        if current is None or (meter.remaining is not None and current.remaining is None):
            meters[kind] = meter
    return list(meters.values())


class OpenCodeProvider(Provider):
    name = "opencode"
    display = "OpenCode Go"
    supports_usage = True
    supports_execution = True
    needs_fallback_confirmation = True
    fallback_setting = (
        "OpenCode Go: turn off 'Use balance' and 'Extra Usage' on the Go subscription page "
        "so requests stop at the allowance instead of spending prepaid credit."
    )
    usage_note = f"poll {USAGE_URL} with the Go key"

    def read_usage(self, db, account, pool, windows, now, settings):
        key = account_key(account, required=True)
        try:
            response = httpx.get(
                USAGE_URL,
                headers={
                    "Authorization": f"Bearer {key}",
                    "User-Agent": "autoburn/0.1",
                    "Accept": "application/json",
                },
                timeout=20.0,
            )
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"usage request failed: {type(exc).__name__}") from exc
        if response.status_code == 401:
            raise ProviderUnavailable("Go key rejected by the usage endpoint (401)")
        if response.status_code >= 400:
            raise ProviderUnavailable(f"usage endpoint returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise ProviderUnavailable("usage endpoint returned non-JSON") from exc
        meters = _parse_payload(payload)
        if not meters:
            raise ProviderUnavailable(
                "usage response schema not recognized; raw keys stored nowhere. "
                "Update autoburn.providers.opencode parsing or import manually."
            )
        return meters

    def build_harness(self, account, prompt, workspace, settings):
        model = account_get(account, "model") or ""
        template = account_get(account, "exec_template")
        if template:
            argv = [part.replace("{model}", model).replace("{prompt}", prompt) for part in template.split("\x00")]
        else:
            argv = ["opencode", "run"]
            if model:
                argv += ["--model", model]
            argv.append(prompt)
        return HarnessSpec(argv=argv, note="OpenCode CLI keeps its auth in the account home")

    def login_argv(self, account, settings):
        return ["opencode", "auth", "login"]
