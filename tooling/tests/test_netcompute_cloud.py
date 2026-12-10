"""The EU cloud provider in the live profile: configured, checked once, and never in the way.

No request leaves the machine: the provider's adapter gets a transport double.
"""

from __future__ import annotations

import os

import pytest
import yaml
from confidential_audit_support import toolchain
from test_greenpt_backend import Transport

from inferentienet.catalog import DATA_DIR
from inferentienet.httpjson import request_json
from inferentienet.netcompute import session as live
from inferentienet.providers import GreenPTBackend
from inferentienet.providers import config as provider_config
from inferentienet.providers.backends import DEMO_MESSAGES, EU_BASE, GLM_FLASH_MODEL

OPEN = {"organisation": "gemeenten", "class": "openbaar", "tier": "interactief", "task": "chat"}
KEY = "test-key-not-real"


def provider_file(directory, **changes):
    """An operator's private provider file: fixed budgets and the assurances the policy asks for."""
    cfg = yaml.safe_load((DATA_DIR / "providers.yaml").read_text())
    cfg.update(
        verified_commercial_properties=["eu_jurisdiction", "zdr"],
        commercial_assurance_reference="owner-confirmed-test",
        account_budget_eur="20",
        org_budgets_eur={org: "5" for org in provider_config.ORGS},
    )
    cfg.update(changes)
    path = directory / "providers.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


def snapshot(session):
    status, body, _ = request_json(session.urls["gemeenten"] + "/demo/v1/snapshot")
    assert status == 200
    provider = next(row for row in body["providers"] if row["id"] == "greenpt-eu")
    return provider, {entry["code"] for entry in body["errors"] if entry["provider_id"] == "greenpt-eu"}


def run(session, request, timeout=90):
    import time

    status, body = session.submit(request)
    assert status == 202, body
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and session.job(body["handle"])["state"] == "running":
        time.sleep(0.1)
    return session.job(body["handle"])


def test_the_gateways_reach_the_eu_cloud_provider_under_a_fixed_budget(tmp_path, monkeypatch):
    zk = toolchain()
    transport = Transport(model=GLM_FLASH_MODEL, price=0.11)
    monkeypatch.setattr(
        provider_config, "GreenPTBackend", lambda **options: GreenPTBackend(transport=transport, **options)
    )
    state = tmp_path / "budget"
    logged = []
    cloud = {"config": provider_file(tmp_path), "key": KEY, "state": state}
    with live.LiveSession(
        tmp_path / "run",
        zk.binary,
        zk.artifacts,
        curve=zk.manifest["curve"],
        rows=8,
        log=logged.append,
        cloud=cloud,
    ) as session:
        assert session.cloud["model"] == GLM_FLASH_MODEL
        assert any(line.startswith("EU cloud provider configured: " + GLM_FLASH_MODEL) for line in logged)
        # The key was in the environment only while the gateways read it, and is in no log line.
        assert "GREENPT_API_KEY" not in os.environ and not any(KEY in line for line in logged)
        # Each gateway claimed its part of a new allocation, in the private journal directory.
        markers = sorted(path.name for path in state.glob("*.spent-allocation"))
        assert len(markers) == 4 and all(name.startswith(session.cloud["allocation"]) for name in markers)
        assert state.stat().st_mode & 0o077 == 0
        # The gateway's own snapshot: ready, the pinned model, the whole budget still there.
        provider, errors = snapshot(session)
        assert (provider["status"], provider["model_id"], provider["execution_mode"]) == (
            "ready",
            GLM_FLASH_MODEL,
            "live",
        )
        assert provider["budget_remaining_eur"] == 20.0 and "not_configured" not in errors

        # One fixed synthetic question, through a gateway, to the provider; counts only come back.
        outcome = session.cloud_check()
        assert outcome == {
            "state": "completed",
            "reason": "completed",
            "http_status": 200,
            "model": GLM_FLASH_MODEL,
            "input_tokens": 16,
            "output_tokens": 4,
            "usage_source": "provider_reported",
            "elapsed_ms": outcome["elapsed_ms"],
        }
        sent = [payload for url, payload in transport.calls if url == EU_BASE + "/chat/completions"]
        assert len(sent) == 1 and sent[0]["messages"] == DEMO_MESSAGES and sent[0]["model"] == GLM_FLASH_MODEL
        provider, errors = snapshot(session)
        assert provider["status"] == "ready" and 0 < provider["budget_remaining_eur"] < 20.0 and not errors

        # The demo's own job path is what it was: mock execution at an organisation's site.
        view = run(session, OPEN)
        steps = {step["id"]: step for step in view["steps"]}
        assert view["state"] == "completed" and steps["execution"]["facts"]["execution_mode"] == "mock"
        assert len([1 for url, _ in transport.calls if url == EU_BASE + "/chat/completions"]) == 1


@pytest.mark.parametrize(
    "fault",
    ["no_budget", "no_assurance", "provider_unreachable", "price_above_ceiling"],
)
def test_the_session_starts_without_the_provider_when_it_cannot_be_set_up(tmp_path, monkeypatch, fault):
    zk = toolchain()
    transport = Transport(model=GLM_FLASH_MODEL, price=0.5 if fault == "price_above_ceiling" else 0.11)

    def backend(**options):
        if fault == "provider_unreachable":
            raise ValueError("GreenPT EU model discovery failed")
        return GreenPTBackend(transport=transport, **options)

    monkeypatch.setattr(provider_config, "GreenPTBackend", backend)
    changes = {
        "no_budget": {
            "account_budget_eur": "0",
            "org_budgets_eur": {org: "0" for org in provider_config.ORGS},
        },
        "no_assurance": {"verified_commercial_properties": ["eu_jurisdiction"]},
    }.get(fault, {})
    logged = []
    cloud = {"config": provider_file(tmp_path, **changes), "key": KEY, "state": tmp_path / "budget"}
    with live.LiveSession(
        tmp_path / "run",
        zk.binary,
        zk.artifacts,
        curve=zk.manifest["curve"],
        rows=8,
        log=logged.append,
        cloud=cloud,
    ) as session:
        assert session.cloud is None and "GREENPT_API_KEY" not in os.environ
        assert any(line.startswith("EU cloud provider not configured (") for line in logged)
        assert not any(KEY in line for line in logged)
        provider, errors = snapshot(session)
        assert provider["status"] == "unconfigured" and "not_configured" in errors
        # Everything else works as without the option.
        assert run(session, OPEN)["state"] == "completed"
        assert not [1 for url, _ in transport.calls if url == EU_BASE + "/chat/completions"]
