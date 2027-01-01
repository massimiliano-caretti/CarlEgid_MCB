"""
CN-8 (owner decision 2026-12-01): X-Api-Key as an opt-in fallback for old PrusaLink (MK3 firmware), off by default;
HTTP Digest stays the default.

Fake printers (httpx.MockTransport): an old one that has only the legacy OctoPrint-style API with an API key
(Prusa-Link-Web spec/openapi-legacy.yaml), a new one that answers /api/v1 with digest.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.domains.engineering.fabrication import FabricationError
from engine.domains.engineering.fabrication.machines import Client, Connection

CHALLENGE = 'Digest realm="Printer API", nonce="abc123", qop="auth", algorithm=MD5'
KEY = "OldMk3ApiKey12"  # gitleaks:allow (a fake key for the test printer)


def _old_printer(seen: list, v1_status: int = 404, v1_headers: dict | None = None):
    """PrusaLink of an old MK3 firmware: /api/v1 missing (or no digest), the legacy API checks X-Api-Key."""
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"method": request.method, "path": request.url.path,
                     "api_key": request.headers.get("x-api-key"), "authorization": request.headers.get("authorization"),
                     "body": request.content})
        if request.url.path.startswith("/api/v1/"):
            return httpx.Response(v1_status, headers=v1_headers or {})
        if request.headers.get("x-api-key") != KEY:
            return httpx.Response(401)
        if request.url.path == "/api/printer":
            return httpx.Response(200, json={"state": {"text": "Printing"},
                                             "temperature": {"tool0": {"actual": 214.8, "target": 215},
                                                             "bed": {"actual": 60, "target": 60}}})
        if request.url.path == "/api/job" and request.method == "GET":
            return httpx.Response(200, json={"job": {"file": {"name": "benchy.gcode"}},
                                             "progress": {"completion": 42.0, "printTime": 600, "printTimeLeft": 900},
                                             "state": "Printing"})
        if request.method == "POST":
            return httpx.Response(204)
        return httpx.Response(404)
    return handler


def _new_printer(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "api_key": request.headers.get("x-api-key"),
                     "authorization": request.headers.get("authorization") or ""})
        if not (request.headers.get("authorization") or "").startswith("Digest "):
            return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})
        return httpx.Response(200, json={"printer": {"state": "PRINTING", "temp_nozzle": 215}, "job": {"id": 3, "progress": 25}})
    return handler


def _run(handler, scenario, key: str = KEY, fallback: bool = True):
    async def main():
        connection = Connection("MK3S", "prusalink", "http://192.168.1.70", key=key)
        async with Client(connection, transport=httpx.MockTransport(handler), api_key_fallback=fallback) as client:
            return await scenario(client)
    return asyncio.run(main())


async def _status(client):
    return await client.status()


def test_the_fallback_is_off_by_default_and_the_key_never_travels_in_a_header():
    from engine.core.settings.science_engineering import FabricationSettings

    assert FabricationSettings().prusalink_api_key_fallback is False
    seen: list = []
    with pytest.raises(FabricationError):
        _run(_old_printer(seen), _status, fallback=False)
    assert seen and all(s["api_key"] is None for s in seen)
    assert [s["path"] for s in seen] == ["/api/v1/status"]


def test_an_old_firmware_without_api_v1_is_read_through_the_legacy_api_with_its_key():
    seen: list = []
    status = _run(_old_printer(seen), _status)
    assert status["state"] == "Printing" and status["file"] == "benchy.gcode" and status["progress_pct"] == 42.0
    assert status["temperatures"]["tool0"] == {"actual": 214.8, "target": 215}
    assert [s["path"] for s in seen] == ["/api/v1/status", "/api/printer", "/api/job"]
    assert seen[0]["api_key"] is None                                    # the probe never carries the key
    assert all(s["api_key"] == KEY and s["authorization"] is None for s in seen[1:])


def test_a_401_without_a_digest_challenge_also_falls_back():
    seen: list = []
    status = _run(_old_printer(seen, v1_status=401, v1_headers={"WWW-Authenticate": 'ApiKey realm="PrusaLink"'}), _status)
    assert status["state"] == "Printing" and seen[-1]["api_key"] == KEY


def test_a_refused_digest_password_never_falls_back_to_a_header():
    seen: list = []

    def wrong_password(request):
        seen.append({"path": request.url.path, "api_key": request.headers.get("x-api-key")})
        return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})

    with pytest.raises(FabricationError, match="refused"):
        _run(wrong_password, _status)
    assert all(s["api_key"] is None and s["path"] == "/api/v1/status" for s in seen)


def test_a_user_colon_password_secret_never_falls_back():
    seen: list = []
    with pytest.raises(FabricationError):
        _run(_old_printer(seen), _status, key="maker:secret")
    assert all(s["api_key"] is None for s in seen)


def test_a_new_firmware_keeps_digest_and_the_probe_answer_is_reused():
    seen: list = []
    status = _run(_new_printer(seen), _status)
    assert status["state"] == "PRINTING" and status["job_id"] == 3
    assert [s["path"] for s in seen] == ["/api/v1/status", "/api/v1/status"]   # challenge + answer, no second read
    assert all(s["api_key"] is None for s in seen) and seen[-1]["authorization"].startswith("Digest ")


@pytest.mark.parametrize("action,body", [("pause", {"command": "pause", "action": "pause"}),
                                         ("resume", {"command": "pause", "action": "resume"}),
                                         ("cancel", {"command": "cancel"})])
def test_legacy_control_uses_the_octoprint_style_job_commands(action, body):
    seen: list = []

    async def scenario(client):
        return await client.control(action)

    result = _run(_old_printer(seen), scenario)
    assert result["sent"]
    posted = [s for s in seen if s["method"] == "POST"]
    assert [s["path"] for s in posted] == ["/api/job"] and json.loads(posted[0]["body"]) == body
    assert posted[0]["api_key"] == KEY


def test_legacy_print_file_uploads_then_selects_and_prints(tmp_path):
    gcode = tmp_path / "cube.gcode"
    gcode.write_text("G28\n")
    seen: list = []

    async def scenario(client):
        return await client.control("print_file", gcode)

    result = _run(_old_printer(seen), scenario)
    assert result["sent"] and result["file"] == "cube.gcode"
    posted = [s for s in seen if s["method"] == "POST"]
    assert [s["path"] for s in posted] == ["/api/files/local", "/api/files/local/cube.gcode"]
    assert b'name="print"' not in posted[0]["body"]                       # started once, by the second call
    assert json.loads(posted[1]["body"]) == {"command": "select", "print": True}
