from __future__ import annotations

import json
from datetime import datetime, timezone

from autoburn.config import Settings
from autoburn.providers.omp import _CACHE, _parse_usage, model_provider
from autoburn.providers.omp import OmpProvider


PAYLOAD = {
    "reports": [
        {
            "provider": "zai",
            "limits": [
                {
                    "id": "zai:5h",
                    "label": "5 Hours",
                    "window": {"id": "5h", "resetsAt": 1766426400000},
                    "amount": {"used": 212, "limit": 12000, "remaining": 11788, "unit": "credits"},
                    "status": "ok",
                },
                {
                    "id": "zai:weekly",
                    "label": "Weekly",
                    "window": {"id": "1w", "resetsAt": 1767031200000},
                    "amount": {"usedFraction": 0.25, "remainingFraction": 0.75, "unit": "percent"},
                    "status": "ok",
                },
                {
                    "id": "zai:balance",
                    "label": "Balance",
                    "window": None,
                    "amount": {"remaining": 4, "unit": "usd"},
                },
            ],
        }
    ]
}


def test_omp_model_provider_mapping():
    assert model_provider("zai/glm-5.3-flash") == "zai"
    assert model_provider("opencode/grok-code") == "opencode-go"
    assert model_provider("anthropic/claude-opus-5") == "anthropic"
    assert model_provider("command-code/glm-5.4") == "commandcode"
    assert model_provider("tokenpool/deepseek") == "tokenpool"


def test_omp_usage_parser_percent_and_credits():
    meters = {meter.kind: meter for meter in _parse_usage(PAYLOAD, "zai")}
    assert set(meters) == {"5h", "weekly"}
    assert meters["5h"].unit == "credits"
    assert meters["5h"].remaining == 11788
    assert meters["weekly"].unit == "percent"
    assert meters["weekly"].used == 25
    assert meters["weekly"].remaining == 75
    assert meters["5h"].reset_at is not None


def test_omp_harness_uses_mar_agent_dir(settings):
    account = {"name": "omp-zai", "model": "zai/glm-5.3-flash", "home_dir": str(settings.account_home("omp-zai"))}
    spec = OmpProvider().build_harness(account, "review this", settings.data_dir, settings)
    assert spec.argv[:3] == ["omp", "-p", "--no-session"]
    assert "--model" in spec.argv
    assert spec.argv[spec.argv.index("--model") + 1] == "zai/glm-5.3-flash"
    assert spec.argv[-1] == "review this"
    assert spec.env_extra["PI_CODING_AGENT_DIR"] == str(settings.omp_agent_dir)


def test_omp_read_usage_runs_json_command(settings, monkeypatch):
    settings.omp_agent_dir.mkdir(parents=True, exist_ok=True)
    _CACHE.clear()
    calls = []

    class Completed:
        returncode = 0
        stdout = json.dumps(PAYLOAD)
        stderr = ""

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return Completed()

    monkeypatch.setattr("autoburn.providers.omp.subprocess.run", fake_run)
    account = {
        "name": "omp-zai",
        "model": "zai/glm-5.3-flash",
        "home_dir": str(settings.account_home("omp-zai")),
    }
    meters = OmpProvider().read_usage(
        None, account, "zai", [], datetime.now(timezone.utc), settings
    )
    assert {meter.kind for meter in meters} == {"5h", "weekly"}
    argv, kwargs = calls[0]
    assert argv == ["omp", "usage", "--json", "--provider", "zai"]
    assert kwargs["env"]["PI_CODING_AGENT_DIR"] == str(settings.omp_agent_dir)
