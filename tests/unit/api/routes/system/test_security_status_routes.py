"""
SR26-38 over HTTP (engine/api/routes/system/health.py): GET /api/system/security answers the owner with every line
(and never a network user: owner only), POST .../sandbox-test runs the self-test and answers its line, POST
.../private-files applies only the preview the status showed (a stale token: 409, nothing changed) on the test's own
temporary data folder and local settings, POST .../audit-checkpoint needs {accept: true}. The start-up step runs
the background checks in a thread after the warm-ups, and the "Security checks" system job is registered.
"""

from __future__ import annotations

import stat

from fastapi.testclient import TestClient

from engine.sandbox.core import self_test

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_the_owner_reads_the_status_and_a_network_user_cannot(isolated_settings, monkeypatch):
    from engine.main import create_app

    monkeypatch.setattr(self_test, "run", lambda agent, timeout_s=0: self_test._cache.update(result={
        "state": "working", "reason": "", "backend": "bubblewrap", "checks": {}, "key": self_test.config_key(agent),
        "checked_at": 1e12, "duration_ms": 5}) or self_test._cache["result"])
    app = create_app()
    with TestClient(app, client=LOCAL) as local:
        status = local.get("/api/system/security")
        assert status.status_code == 200
        body = status.json()
        assert [line["id"] for line in body["lines"]][:3] == ["sandbox", "local_proof", "seal"]
        assert len(body["lines"]) == 10 and set(body["counts"]) == {"ok", "off", "unavailable", "unknown", "failed"}
        line = local.post("/api/system/security/sandbox-test")
        assert line.status_code == 200 and line.json()["id"] == "sandbox" and line.json()["state"] == "ok"
        lan = TestClient(app, client=LAN)
        response = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123"})
        headers = {"Authorization": f"Bearer {response.json()['token']}"} if response.status_code == 200 else {}
        assert lan.get("/api/system/security", headers=headers).status_code in (401, 403)
        assert lan.post("/api/system/security/sandbox-test", headers=headers).status_code in (401, 403)
    self_test.forget()


def test_the_private_files_fix_applies_only_the_previewed_change(isolated_settings):
    from engine.main import create_app

    data = isolated_settings.paths.data_dir
    with TestClient(create_app(), client=LOCAL) as local:
        data.chmod(0o775)
        lines = {line["id"]: line for line in local.get("/api/system/security").json()["lines"]}
        preview = lines["private_files"]
        assert preview["state"] == "failed"
        token = preview["data"]["token"]
        assert any(change["path"] == str(data) and change["target"] == "0700" for change in preview["data"]["changes"])
        refused = local.post("/api/system/security/private-files", json={"token": "stale"})
        assert refused.status_code == 409 and _mode(data) == 0o775
        done = local.post("/api/system/security/private-files", json={"token": token})
        assert done.status_code == 200 and done.json()["failed"] == []
        assert _mode(data) == 0o700
        after = {line["id"]: line for line in local.get("/api/system/security").json()["lines"]}
        assert after["private_files"]["data"]["changes"] == []


def test_the_audit_checkpoint_is_accepted_only_when_asked(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=LOCAL) as local:
        assert local.post("/api/system/security/audit-checkpoint", json={}).status_code == 400
        accepted = local.post("/api/system/security/audit-checkpoint", json={"accept": True})
        assert accepted.status_code == 200 and accepted.json()["lines"] >= 0


def test_the_background_checks_start_after_the_warm_ups_and_run_daily(isolated_settings, monkeypatch):
    import asyncio

    from engine.app import warm_up
    from engine.maintenance import security_status

    calls = []
    monkeypatch.setattr(security_status, "background_checks", lambda settings, database: calls.append(
        (settings, database)) or {"sandbox": "working"})
    services = type("S", (), {"settings": isolated_settings, "database": "db"})()
    assert asyncio.run(warm_up.security_checks(services)()) == "{'sandbox': 'working'}"
    assert calls == [(isolated_settings, "db")]
    source = (warm_up.__file__)
    text = open(source, encoding="utf-8").read()
    assert '("security self-checks", security_checks(services))' in text      # last of the serial warm-ups
    from engine.app import main
    assert 'add_system_job(mark("Security checks"), 24 * 3600, security_checks(services))' in \
        open(main.__file__, encoding="utf-8").read()
