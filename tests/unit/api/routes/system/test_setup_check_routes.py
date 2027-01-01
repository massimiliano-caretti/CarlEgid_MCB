"""
EV-10 over HTTP (engine/api/routes/system/health.py): GET /api/system/setup-check answers the owner with the facts and
the rows (never a network user: owner only, it shows this computer); POST .../apply writes only a row the card proposes
(an unknown or no longer proposed row: 409, nothing written), into the test's own settings.local.yaml; .../skip folds
the card; .../reset takes back what the card wrote and shows it again. The facts are a fixture: no Ollama, no GPU.
"""

from __future__ import annotations

import yaml
from fastapi.testclient import TestClient

from engine.maintenance import setup_check

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
FACTS = {"gpu": {"available": True, "total_mb": 8188, "names": ["fake-gpu"]}, "ram": {"total_mb": 7800},
         "cpus": 8, "ollama": {"reachable": True, "installed": ["qwen3:1.7b", "bge-m3"], "sizes_mb": {}},
         "catalogue": {"qwen3:1.7b": {"uses": ["chat"], "verdict": "gpu", "usable_ctx": 32768, "size_gb": 1.4,
                                      "installed": True}},
         "proposals": {"chat": {"model": "qwen3.5:4b", "reason": "fits_gpu"}},
         "installed_proposals": {"chat": {"model": "qwen3:1.7b", "reason": "fits_gpu"}},
         "min_context": {"chat": 8192, "coding": 32768}, "budget_mb": 13000, "tuning": {"status": "tuned"},
         "disk": {"status": "ok", "free_gb": 100.0, "total_gb": 500.0},
         "engines": {"llamacpp": None, "selector": False, "calibrated": False}, "cpu_max_reread_s": 90}


def _local(settings_file):
    return (yaml.safe_load(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else None) or {}


def test_the_owner_reads_applies_skips_and_resets_and_a_network_user_cannot(isolated_settings, monkeypatch):
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.main import create_app

    async def facts(services, refresh=False):
        return dict(FACTS)

    monkeypatch.setattr(setup_check, "read_facts", facts)
    local = local_config_path(config_file())
    app = create_app()
    with TestClient(app, client=LOCAL) as owner:
        card = owner.get("/api/system/setup-check")
        assert card.status_code == 200
        rows = {row["id"]: row for row in card.json()["rows"]}
        assert rows["chat_model"]["value"] == "qwen3:1.7b" and rows["keep_alive"]["value"] == "5m"
        assert set(card.json()["counts"]) == {"suggest", "unknown", "yours", "info", "applied", "ok"}
        assert owner.post("/api/system/setup-check/apply", json={"id": "nope"}).status_code == 409
        assert owner.post("/api/system/setup-check/apply", json={"id": "disk"}).status_code == 409   # nothing to apply
        assert "router" not in _local(local)
        done = owner.post("/api/system/setup-check/apply", json={"id": "chat_model"})
        assert done.status_code == 200 and done.json()["written"] == "router.fast_model"
        assert _local(local)["router"]["fast_model"] == "qwen3:1.7b"
        again = owner.post("/api/system/setup-check/apply", json={"id": "chat_model"})
        assert again.status_code == 409                              # applied: no longer a recommendation
        skipped = owner.post("/api/system/setup-check/skip", json={"skip": True}).json()
        assert skipped["skipped"] is True and skipped["rows"] == [] and skipped["applied"] == 1
        reset = owner.post("/api/system/setup-check/reset").json()
        assert reset["removed"] == ["router.fast_model"] and reset["skipped"] is False and reset["applied"] == 0
        assert "router" not in _local(local)
        lan = TestClient(app, client=LAN)
        response = lan.post("/api/auth/register", json={"username": "netuser", "password": "segreta123"})
        headers = {"Authorization": f"Bearer {response.json()['token']}"} if response.status_code == 200 else {}
        assert lan.get("/api/system/setup-check", headers=headers).status_code in (401, 403)
        assert lan.post("/api/system/setup-check/reset", headers=headers).status_code in (401, 403)
    setup_check.forget()
