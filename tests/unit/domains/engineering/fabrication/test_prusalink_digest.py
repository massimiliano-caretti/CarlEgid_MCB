"""PrusaLink is reached with HTTP Digest, as its /api/v1 OpenAPI spec declares (CN-8 review, 2026-10-29).

Prusa-Link-Web spec/openapi.yaml: "security: digestAuth" (user "maker" by default); X-API-Key belongs only to the
legacy API. The mock printer below answers like PrusaLink: 401 with a Digest challenge, then the job.
"""

from __future__ import annotations

import asyncio

import httpx

from engine.domains.engineering.fabrication.machines import Client, Connection

CHALLENGE = 'Digest realm="Printer API", nonce="abc123", qop="auth", algorithm=MD5'


def _printer(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "api_key": request.headers.get("x-api-key"),
                     "authorization": request.headers.get("authorization") or ""})
        if not request.headers.get("authorization", "").startswith("Digest "):
            return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})
        return httpx.Response(200, json={"printer": {"state": "PRINTING", "temp_nozzle": 215},
                                         "job": {"id": 3, "progress": 25}})
    return handler


def _status(key: str, seen: list) -> dict:
    async def scenario():
        connection = Connection("MK4", "prusalink", "http://192.168.1.60", key=key)
        async with Client(connection, transport=httpx.MockTransport(_printer(seen))) as client:
            return await client.status()
    return asyncio.run(scenario())


def test_the_password_is_answered_with_digest_as_maker_and_never_sent_in_a_header():
    seen: list = []
    status = _status("s3cretPass", seen)
    assert status["state"] == "PRINTING" and status["job_id"] == 3
    assert [s["path"] for s in seen] == ["/api/v1/status", "/api/v1/status"]           # challenge, then the answer
    answer = seen[-1]["authorization"]
    assert answer.startswith("Digest ") and 'username="maker"' in answer
    assert all(s["api_key"] is None and "s3cretPass" not in s["authorization"] for s in seen)


def test_a_user_name_can_be_given_as_user_colon_password():
    seen: list = []
    _status("owner:pa:ss", seen)
    assert 'username="owner"' in seen[-1]["authorization"]


def test_octoprint_keeps_its_api_key_header():
    seen: list = []

    def handler(request):
        seen.append(request.headers.get("x-api-key"))
        return httpx.Response(200, json={})

    async def scenario():
        async with Client(Connection("O", "octoprint", "http://192.168.1.61", key="k"),
                          transport=httpx.MockTransport(handler)) as client:
            await client.status()
    asyncio.run(scenario())
    assert seen == ["k", "k"]
