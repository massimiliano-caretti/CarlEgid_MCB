"""
"Stop everything of mine" through the real engine under the response-contract guard (engine/api/routes/chat/tasks.py):
nothing is stopped without {confirm: true}, a press holds the caller's runs (twice: the same hold), Resume lifts it.
"""

from __future__ import annotations

from engine.core.platform import agents_block
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_confirm_stop_twice_and_resume(isolated_settings):
    with _client() as client:
        try:
            assert _ok(client.get("/api/runs/hold")) == {"held": False, "since": None}
            refused = client.post("/api/runs/stop-everything", json={})
            assert refused.status_code == 400 and not agents_block.held_for(None)
            first = _ok(client.post("/api/runs/stop-everything", json={"confirm": True}))
            assert first["held"] is True and first["already_held"] is False and first["since"]
            assert set(first["stopped"]) == {"scheduled", "background", "woken", "detached", "projects"}
            assert first["still_stopping"] == 0 and isinstance(first["left"], list)
            second = _ok(client.post("/api/runs/stop-everything", json={"confirm": True}))
            assert second["already_held"] is True and second["since"] == first["since"]
            assert sum(second["stopped"].values()) == 0
            assert _ok(client.get("/api/runs/hold")) == {"held": True, "since": first["since"]}
            assert _ok(client.post("/api/runs/resume")) == {"held": False, "since": None, "skipped": 0}
        finally:
            agents_block.set_held(None, False)
