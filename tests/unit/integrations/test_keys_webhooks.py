"""
I21: signed outbound webhooks at the end of an automation (engine/integrations/webhooks.py,
engine/api/routes/integrations/webhooks.py, the automation fields and the end-of-run hooks).

Signature and replay window, the SSRF rules (public / LAN only explicitly / never CarlEgid's own services / never
link-local), bounded retries, no secrets in the payload, off by default, owner-only routes and options.
No real network: DNS answers and the HTTP endpoint are fakes.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.integrations import webhooks
from engine.integrations.webhooks import (EVENT_COMPLETED, SIGNATURE_HEADER, TIMESTAMP_HEADER, check_target,
                                          notify_automation, sign, verify_signature)

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
OWN_PORTS = {8780, 8781, 11434}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def fake_dns(monkeypatch):
    """host name -> address list; IP literals resolve to themselves."""
    table: dict[str, list[str]] = {"hooks.example.com": ["93.184.216.34"], "n8n.lan": ["192.168.1.20"],
                                   "localhost": ["127.0.0.1"]}

    async def getaddrinfo(self, host, port, *args, **kwargs):
        addresses = table.get(host, [host])
        return [(2, 1, 6, "", (address, port)) for address in addresses]

    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", getaddrinfo)
    return table


@pytest.fixture()
def no_sleep(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
    monkeypatch.setattr(webhooks.asyncio, "sleep", sleep)
    return slept


def recording_client(statuses):
    """An httpx client whose endpoint answers the given statuses in order; records the requests."""
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(statuses[min(len(seen) - 1, len(statuses) - 1)])
    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def enable(services, **extra):
    services.settings.integrations["webhooks"] = {"enabled": True, **extra}


# --------------------------------------------------------------------------- #
# Signature
# --------------------------------------------------------------------------- #

def test_signature_roundtrip_replay_and_tampering():
    body = b'{"event":"x"}'
    signature = sign("whsec_abc", 1_000_000, body)
    assert signature.startswith("v1=")
    assert verify_signature("whsec_abc", "1000000", signature, body, now=1_000_100)
    assert not verify_signature("whsec_abc", "1000000", signature, body, now=1_000_000 + 301)    # replayed later
    assert not verify_signature("whsec_abc", "1000000", signature, body + b" ", now=1_000_100)   # body changed
    assert not verify_signature("other", "1000000", signature, body, now=1_000_100)
    assert not verify_signature("whsec_abc", "soon", signature, body, now=1_000_100)


# --------------------------------------------------------------------------- #
# SSRF guard
# --------------------------------------------------------------------------- #

def test_targets_public_lan_own_services_and_metadata(fake_dns):
    assert run(check_target("https://hooks.example.com/x", False, OWN_PORTS)) is None
    assert "local network" in run(check_target("http://n8n.lan:5678/webhook", False, OWN_PORTS))
    assert run(check_target("http://n8n.lan:5678/webhook", True, OWN_PORTS)) is None
    assert run(check_target("http://127.0.0.1:5678/hook", True, OWN_PORTS)) is None                # n8n on this PC
    assert "own services" in run(check_target("http://127.0.0.1:8780/api/x", True, OWN_PORTS))
    assert "own services" in run(check_target("http://localhost:11434/api/x", True, OWN_PORTS))
    for url in ("http://169.254.169.254/latest/meta-data", "http://224.0.0.1/x", "http://[fe80::1]/x"):
        assert run(check_target(url, True, OWN_PORTS)) is not None, url                           # never
    assert run(check_target("ftp://hooks.example.com/x", True, OWN_PORTS)) is not None
    assert run(check_target("https://user:pw@hooks.example.com/x", True, OWN_PORTS)) is not None
    fake_dns["rebind.example.com"] = ["93.184.216.34", "10.0.0.5"]                               # one private answer
    assert run(check_target("https://rebind.example.com/x", False, OWN_PORTS)) is not None


# --------------------------------------------------------------------------- #
# Sending
# --------------------------------------------------------------------------- #

def owner_task(endpoint_id, **extra):
    return {"id": "task1", "title": "Morning digest", "user_id": None, "webhooks": [endpoint_id], **extra}


def test_off_by_default_nothing_is_sent(services, fake_dns):
    endpoint, _ = services.webhooks.create("n8n", "https://hooks.example.com/x")
    client, seen = recording_client([200])
    assert services.settings.integrations.get("webhooks", {}).get("enabled") in (None, False)
    assert run(notify_automation(services, owner_task(endpoint["id"]), "completed", "c1", client=client)) == []
    assert seen == []


def test_signed_event_without_secrets_and_report_only_when_opted_in(services, fake_dns):
    enable(services)
    plain, secret = services.webhooks.create("n8n", "https://hooks.example.com/x")
    with_report, _ = services.webhooks.create("ha", "https://hooks.example.com/y", include_report=True)
    client, seen = recording_client([200])
    report = "Done. token ghp_" + "a" * 36 + " used"
    task = {**owner_task(plain["id"]), "webhooks": [plain["id"], with_report["id"]]}
    outcomes = run(notify_automation(services, task, "completed", "c1", report=report, client=client))
    assert outcomes == ["ok (200)", "ok (200)"]
    first, second = (json.loads(request.content) for request in seen)
    assert first["event"] == EVENT_COMPLETED and first["automation"] == {"id": "task1", "title": "Morning digest"}
    assert "report" not in first and secret not in seen[0].content.decode()
    assert "ghp_" + "a" * 36 not in second["report"] and "Done." in second["report"]            # masked
    request = seen[0]
    assert verify_signature(secret, request.headers[TIMESTAMP_HEADER], request.headers[SIGNATURE_HEADER], request.content)
    assert services.webhooks.get(plain["id"])["last_status"] == "ok (200)"


def test_bounded_retries_on_5xx_and_none_on_4xx(services, fake_dns, no_sleep):
    enable(services, max_attempts=3)
    endpoint, _ = services.webhooks.create("n8n", "https://hooks.example.com/x")
    client, seen = recording_client([500, 503, 502, 200])
    assert run(notify_automation(services, owner_task(endpoint["id"]), "failed", None, client=client)) == ["HTTP 502"]
    assert len(seen) == 3 and no_sleep == [1.0, 4.0]
    client, seen = recording_client([404])
    assert run(notify_automation(services, owner_task(endpoint["id"]), "completed", None, client=client)) == ["HTTP 404"]
    assert len(seen) == 1


def test_lan_endpoint_needs_the_explicit_permission(services, fake_dns):
    enable(services)
    refused, _ = services.webhooks.create("n8n", "http://n8n.lan:5678/webhook")
    allowed, _ = services.webhooks.create("n8n-lan", "http://n8n.lan:5678/webhook", allow_lan=True)
    client, seen = recording_client([200])
    task = {**owner_task(refused["id"]), "webhooks": [refused["id"], allowed["id"]]}
    outcomes = run(notify_automation(services, task, "completed", None, client=client))
    assert outcomes[0].startswith("refused") and outcomes[1] == "ok (200)" and len(seen) == 1


def test_network_users_automations_never_send(services, fake_dns):
    enable(services)
    endpoint, _ = services.webhooks.create("n8n", "https://hooks.example.com/x")
    user = services.users.register("net", "segreta123-test-passphrase")
    client, seen = recording_client([200])
    task = owner_task(endpoint["id"], user_id=user["id"])
    assert run(notify_automation(services, task, "completed", None, client=client)) == [] and seen == []


def test_secret_is_a_protected_file_and_rotates(services):
    endpoint, secret = services.webhooks.create("n8n", "https://hooks.example.com/x")
    path = services.settings.paths.data_dir / "secrets" / f"webhook_{endpoint['id']}"
    assert path.read_text() == secret and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert "secret" not in json.dumps(services.webhooks.list()).replace("last_status", "")
    rotated = services.webhooks.rotate(endpoint["id"])
    assert rotated != secret and services.webhooks.secret(endpoint["id"]) == rotated
    assert services.webhooks.delete(endpoint["id"]) and not path.exists()
    with pytest.raises(ValueError):
        services.webhooks.create("x", "file:///etc/passwd")


# --------------------------------------------------------------------------- #
# Routes and automations
# --------------------------------------------------------------------------- #

@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):
        yield application


def register(client, username):
    body = client.post("/api/auth/register", json={"username": username, "password": "segreta123-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


AUTOMATION = {"name": "Digest", "skill_text": "# Digest\n\nGoal: a digest\n\n## Steps\n1. do it", "schedule_type": "manual"}


def test_routes_are_owner_only_and_show_the_secret_once(app):
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    register(local, "owner")
    _, headers = register(lan, "net")
    assert lan.get("/api/webhooks", headers=headers).status_code == 403
    assert lan.post("/api/webhooks", json={"url": "https://hooks.example.com/x"}, headers=headers).status_code == 403
    created = local.post("/api/webhooks", json={"name": "n8n", "url": "https://hooks.example.com/x"}).json()
    assert created["secret"].startswith("whsec_")
    listed = local.get("/api/webhooks").json()
    assert listed["enabled"] is False and created["secret"] not in json.dumps(listed)
    assert local.post(f"/api/webhooks/{created['endpoint']['id']}/test").status_code == 409     # off by default
    assert local.post("/api/webhooks", json={"url": "javascript:alert(1)"}).status_code == 400
    assert lan.delete(f"/api/webhooks/{created['endpoint']['id']}", headers=headers).status_code == 403
    assert local.delete(f"/api/webhooks/{created['endpoint']['id']}").status_code == 200


def test_automation_opt_in_is_owner_only_and_fires_at_the_end(app, monkeypatch):
    services = app.state.services
    local, lan = TestClient(app, client=LOCAL), TestClient(app, client=LAN)
    register(local, "owner")
    _, headers = register(lan, "net")
    endpoint = local.post("/api/webhooks", json={"url": "https://hooks.example.com/x"}).json()["endpoint"]
    refused = lan.post("/api/automations", json={**AUTOMATION, "webhooks": [endpoint["id"]]}, headers=headers)
    assert refused.status_code == 403
    task = local.post("/api/automations", json={**AUTOMATION, "webhooks": [endpoint["id"], "missing"]}).json()
    assert task["webhooks"] == [endpoint["id"]] and task["inbound_trigger"] is False
    plain = local.post("/api/automations", json=AUTOMATION).json()
    assert plain["webhooks"] == []                                                  # none selected by default
    fired = []
    monkeypatch.setattr(webhooks, "schedule_automation_webhooks", lambda *args, **kwargs: fired.append((args, kwargs)))
    from engine.assistant.scheduler.automations import deliver_result

    run(deliver_result(services, task, "done", "report", "c1"))
    assert fired and fired[0][0][2] == "completed"


def test_scheduled_failure_fires_the_failed_event(services, monkeypatch):
    from engine.assistant.scheduler.scheduler_service import SchedulerService

    fired = []
    monkeypatch.setattr(webhooks, "schedule_automation_webhooks", lambda *args, **kwargs: fired.append((args, kwargs)))
    from engine.assistant.scheduler.task_store import TaskStore

    scheduler = SchedulerService(services, TaskStore(services.database))
    task = scheduler.tasks.create(None, "Digest", "agent_task", "do it", "manual", {}, automation={"webhooks": ["e1"]})

    async def failing(*args, **kwargs):
        raise RuntimeError("model gone")
    scheduler.run_agent_task = failing
    run(scheduler._run_user_task(task))
    assert fired and fired[0][0][2] == "failed" and fired[0][1]["error"] == "model gone"
