"""Codex app-server: rate limits and unattended turns over JSON-RPC/JSONL.

Docs: https://developers.openai.com/codex/app-server/ (checked 2026-12-22).
Both the legacy ``rateLimits`` view and the per-limit ``rateLimitsByLimitId``
map are deduplicated by limit id.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import Settings
from ..db import DB
from .base import (
    ExecResult,
    HarnessSpec,
    Provider,
    ProviderUnavailable,
    UsageMeter,
    account_get,
    base_env,
    parse_reset,
)


class AppServer:
    def __init__(self, account, settings: Settings, timeout: float = 25.0):
        self.timeout = timeout
        self.proc = subprocess.Popen(
            ["codex", "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=base_env(account, settings),
        )
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.stderr_lines: list[str] = []
        self._next_id = 0
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, None), daemon=True).start()

    def _pump(self, stream, target: queue.Queue | None) -> None:
        try:
            for line in stream:
                if target is None:
                    self.stderr_lines.append(line.rstrip())
                else:
                    target.put(line)
        finally:
            if target is not None:
                target.put(None)

    def notify(self, method: str, params: dict | None = None) -> None:
        payload = {"method": method}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        self._next_id += 1
        request_id = self._next_id
        payload = {"method": method, "id": request_id}
        if params is not None:
            payload["params"] = params
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        return self.collect_until(lambda msg: msg.get("id") == request_id, timeout or self.timeout)

    def collect_until(self, predicate, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            try:
                line = self.lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                break
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if predicate(message):
                return message
        raise ProviderUnavailable("codex app-server did not answer in time")

    def initialize(self) -> None:
        self.request("initialize", {"clientInfo": {"name": "autoburn", "version": "0.1.0"}})
        self.notify("initialized", {})

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def _limit_windows(payload: dict) -> list[dict]:
    """Deduplicated windows from both views, keyed by limitId + window slot."""
    found: dict[tuple[str, str], dict] = {}
    by_id = payload.get("rateLimitsByLimitId")
    if isinstance(by_id, dict) and by_id:
        for limit_id, value in by_id.items():
            if not isinstance(value, dict):
                continue
            for slot in ("primary", "secondary"):
                window = value.get(slot)
                if isinstance(window, dict):
                    found[(str(value.get("limitId") or limit_id), slot)] = window
        return list(found.values())
    legacy = payload.get("rateLimits")
    if isinstance(legacy, dict):
        for slot in ("primary", "secondary"):
            window = legacy.get(slot)
            if isinstance(window, dict):
                found[(str(legacy.get("limitId") or "codex"), slot)] = window
    return list(found.values())


def _kind_for_window(window: dict) -> str:
    minutes = window.get("windowDurationMins")
    try:
        minutes = float(minutes) if minutes is not None else None
    except (TypeError, ValueError):
        minutes = None
    if minutes is not None:
        if minutes <= 360:
            return "5h"
        if minutes <= 7 * 24 * 60:
            return "weekly"
        return "monthly"
    return "primary"


class CodexProvider(Provider):
    name = "codex"
    display = "Codex (ChatGPT)"
    supports_usage = True
    supports_execution = True
    needs_fallback_confirmation = False
    usage_note = "app-server account/rateLimits/read (signed-in ChatGPT account)"

    def login_argv(self, account, settings):
        return ["codex", "login"]

    def read_usage(self, db, account, pool, windows, now, settings):
        server = AppServer(account, settings)
        try:
            server.initialize()
            account_info = server.request("account/read", {"refreshToken": False})
            body = account_info.get("result") or {}
            account_payload = body.get("account")
            if not account_payload:
                raise ProviderUnavailable("Codex is not signed in for this account home")
            rates = server.request("account/rateLimits/read", {})
        finally:
            server.close()
        payload = rates.get("result") or {}
        meters = []
        for window in _limit_windows(payload):
            used = window.get("usedPercent")
            if used is None:
                continue
            limit = 100.0
            used = float(used)
            reset_at = parse_reset(window.get("resetsAt"))
            meters.append(
                UsageMeter(
                    kind=_kind_for_window(window),
                    unit="percent",
                    used=used,
                    remaining=max(0.0, limit - used),
                    limit=limit,
                    reset_at=reset_at,
                    precision="percentage",
                    raw={
                        "windowDurationMins": window.get("windowDurationMins"),
                        "limitId": (payload.get("rateLimits") or {}).get("limitId"),
                    },
                )
            )
        if not meters:
            raise ProviderUnavailable("app-server returned no rate-limit windows")
        return meters

    def build_harness(self, account, prompt, workspace, settings):
        return HarnessSpec(argv=[], note="executed through codex app-server JSON-RPC")

    def run(self, db, account, job, prompt, workspace, settings):
        model = account_get(account, "model") or ""
        server = AppServer(account, settings, timeout=30.0)
        text: list[str] = []
        try:
            server.initialize()
            auth = server.request("account/read", {"refreshToken": False})
            if not (auth.get("result") or {}).get("account"):
                raise ProviderUnavailable("Codex is not signed in for this account home")
            thread = server.request("thread/start", {"model": model} if model else {})
            thread_id = ((thread.get("result") or {}).get("thread") or {}).get("id")
            if not thread_id:
                raise ProviderUnavailable("thread/start returned no thread id")
            server.request(
                "turn/start",
                {"threadId": thread_id, "input": [{"type": "text", "text": prompt}]},
            )
            deadline = time.monotonic() + settings.job_timeout_minutes * 60
            completed = False
            while time.monotonic() < deadline:
                try:
                    message = server.lines.get(timeout=5)
                except queue.Empty:
                    continue
                if message is None:
                    break
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    continue
                method = event.get("method")
                params = event.get("params") or {}
                if method == "item/agentMessage/delta":
                    delta = params.get("delta") or params.get("text")
                    if isinstance(delta, str):
                        text.append(delta)
                elif method in ("turn/completed", "turn/failed", "error"):
                    completed = method == "turn/completed"
                    if method != "turn/completed":
                        text.append(json.dumps(params)[:2000])
                    break
        finally:
            server.close()
        stdout = "".join(text)
        return ExecResult(stdout=stdout, stderr="", exit_code=0 if completed else 1)

    def usage_explanation(self) -> str:
        return self.usage_note
