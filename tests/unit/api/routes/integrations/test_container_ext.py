"""
The container connector (engine/api/routes/integrations/container_ext.py), the contract tests of protocol 1 with a
fake container (httpx.MockTransport, a plain local server on a free port, a self-signed HTTPS one; never 8770-8789):

  - off by default: the route 404, nothing in /api/config; nothing is contacted at start-up, configured or not;
  - a network account that is not the owner gets 403 on api/...; the kit's static files 200 without an account (from
    the network too: the gate lets them through); ".." and other prefixes 404, a write to a static file 404;
  - the request headers dropped (Authorization, Cookie, Host, X-Forwarded-*, Accept-Encoding, CarlEgid's local
    proof...), the host token added only when set; the query and the body passed on; the answer's status and four
    headers passed back, nothing else; HEAD sent as GET and answered without a body;
  - the Server-Sent Events body arrives in pieces: the first piece reaches CarlEgid's client before the container
    writes the second (never buffered);
  - container down: 502 {"detail": "container unreachable"} at once, CarlEgid's own routes keep working;
  - https on loopback without certificate verification (the container's self-signed one); a non-loopback https
    address is off.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engine.api.dependencies import get_access, get_services
from engine.api.routes.integrations import container_ext
from engine.core.settings.extensions import ContainerSettings, ExtensionsSettings
from engine.security.auth.access_policy import Access

OWNER = Access(user=None, local=True)
NETWORK_USER = Access(user={"id": "u2", "role": "user"}, local=False)
HELLO = {"protocol": 1, "accepts": [1], "compatible": True, "kit": "js/host_kit/kit.js", "version": "x",
         "persons": False}

FACE = b"\x89PNG\r\n\x1a\n\x00\xff" * 64                           # an entry's picture: bytes, never a path


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert not 8770 <= port <= 8789
    return port


class Recorder:
    """A fake container behind httpx.MockTransport: records each request, answers like the container would."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.bodies: list[bytes] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        self.bodies.append(await request.aread())
        if request.url.path == "/api/host_kit/hello":
            return httpx.Response(200, json=HELLO, headers={"Cache-Control": "no-store", "Set-Cookie": "c=1",
                                                            "X-Container": "private"})
        if request.url.path.startswith("/js/"):
            return httpx.Response(200, content=b"export function mount() {}",
                                  headers={"Content-Type": "text/javascript", "ETag": '"k1"',
                                           "Last-Modified": "Wed, 23 Dec 2026 08:00:00 GMT"})
        if request.url.path.endswith("/face"):
            return httpx.Response(200, content=FACE, headers={"Content-Type": "image/png", "Cache-Control": "private"})
        return httpx.Response(201, json={"path": request.url.path})


def _minimal_app(url: str, token: str = "", access: Access = OWNER) -> FastAPI:
    app = FastAPI()
    app.include_router(container_ext.router)
    settings = SimpleNamespace(extensions=ExtensionsSettings(container=ContainerSettings(url=url, token=token)))
    app.dependency_overrides[get_services] = lambda: SimpleNamespace(settings=settings)
    app.dependency_overrides[get_access] = lambda: access
    return app


async def _call(app: FastAPI, method: str, path: str, **kwargs) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8780") as client:
        return await client.request(method, path, **kwargs)


@pytest.fixture()
def fake(monkeypatch) -> Recorder:
    recorder = Recorder()
    monkeypatch.setattr(container_ext, "TRANSPORT", httpx.MockTransport(recorder))
    return recorder


# --------------------------------------------------------------------------- #
# The route alone (its dependencies given)
# --------------------------------------------------------------------------- #

def test_headers_dropped_the_token_added_only_when_set_and_four_headers_back(fake):
    sent = {"Authorization": "Bearer carlegid-session", "Cookie": "s=1", "X-Forwarded-For": "10.0.0.9",
            "X-Forwarded-Proto": "https", "Forwarded": "for=1.2.3.4", "X-Real-IP": "1.2.3.4",
            "Accept-Encoding": "gzip", "Origin": "http://127.0.0.1:8781", "Referer": "http://127.0.0.1:8781/",
            "X-CarlEgid-Local-Proof": "proof", "Connection": "keep-alive, X-Hop", "X-Hop": "1",
            "Accept-Language": "it", "If-None-Match": '"k0"'}
    answer = asyncio.run(_call(_minimal_app("http://127.0.0.1:8801"), "GET",
                               "/api/ext/container/api/host_kit/hello?protocol=1", headers=sent))
    assert answer.status_code == 200 and answer.json() == HELLO
    assert set(answer.headers) - {"content-length", "transfer-encoding"} == {"content-type", "cache-control"}
    assert answer.headers["cache-control"] == "no-store"
    request = fake.seen[-1]
    assert str(request.url) == "http://127.0.0.1:8801/api/host_kit/hello?protocol=1"
    dropped = {"authorization", "cookie", "x-forwarded-for", "x-forwarded-proto", "forwarded", "x-real-ip", "origin",
               "referer", "x-carlegid-local-proof", "x-hop"}
    assert not dropped & {name.lower() for name in request.headers}
    assert request.headers["accept-language"] == "it" and request.headers["if-none-match"] == '"k0"'
    assert request.headers["accept-encoding"] == "identity"          # neither the browser's nor httpx's default
    assert request.headers["host"] == "127.0.0.1:8801"

    asyncio.run(_call(_minimal_app("http://127.0.0.1:8801", token="host-token-1"), "GET",
                      "/api/ext/container/api/host_kit/hello", headers={"Authorization": "Bearer carlegid-session"}))
    assert fake.seen[-1].headers["authorization"] == "Bearer host-token-1"


def test_static_files_pass_their_cache_headers_and_head_is_a_get_without_body(fake):
    app = _minimal_app("http://127.0.0.1:8801", access=NETWORK_USER)            # no owner needed for the kit
    answer = asyncio.run(_call(app, "GET", "/api/ext/container/js/host_kit/kit.js"))
    assert answer.status_code == 200 and answer.text == "export function mount() {}"
    assert answer.headers["etag"] == '"k1"' and answer.headers["content-type"] == "text/javascript"
    assert answer.headers["last-modified"] == "Wed, 23 Dec 2026 08:00:00 GMT"
    head = asyncio.run(_call(app, "HEAD", "/api/ext/container/js/host_kit/kit.js"))
    assert head.status_code == 200 and head.content == b"" and head.headers["etag"] == '"k1"'
    assert fake.seen[-1].method == "GET"


def test_paths_methods_and_owner(fake):
    owner = _minimal_app("http://127.0.0.1:8801")
    other = _minimal_app("http://127.0.0.1:8801", access=NETWORK_USER)
    assert asyncio.run(_call(other, "GET", "/api/ext/container/api/interlocutors")).status_code == 403
    assert asyncio.run(_call(other, "POST", "/api/ext/container/api/chat", json={})).status_code == 403
    for path in ("/api/ext/container/js/%2e%2e/api/interlocutors", "/api/ext/container/docs/x",
                 "/api/ext/container/api/", "/api/ext/container/index.html", "/api/ext/container/js//kit.js"):
        assert asyncio.run(_call(owner, "GET", path)).status_code == 404, path
    assert asyncio.run(_call(owner, "POST", "/api/ext/container/js/host_kit/kit.js")).status_code == 404
    assert asyncio.run(_call(owner, "PUT", "/api/ext/container/api/chat")).status_code == 405
    assert fake.seen == []                                                     # nothing refused ever reached it
    for method in ("POST", "PATCH", "DELETE"):
        answer = asyncio.run(_call(owner, method, "/api/ext/container/api/persons/x/wake?y=1", content=b'{"a": 1}',
                                   headers={"Content-Type": "application/json"}))
        assert answer.status_code == 201 and fake.seen[-1].method == method and fake.bodies[-1] == b'{"a": 1}'
        assert fake.seen[-1].url.query == b"y=1"


def test_an_entry_picture_passes_byte_for_byte_to_the_owner_only(fake):
    """GET api/persons/{id}/face (contract of 1da062064): like any api/ path, its bytes and image type unchanged."""
    answer = asyncio.run(_call(_minimal_app("http://127.0.0.1:8801"), "GET", "/api/ext/container/api/persons/p1/face"))
    assert answer.status_code == 200 and answer.content == FACE
    assert answer.headers["content-type"] == "image/png" and answer.headers["cache-control"] == "private"
    other = _minimal_app("http://127.0.0.1:8801", access=NETWORK_USER)
    assert asyncio.run(_call(other, "GET", "/api/ext/container/api/persons/p1/face")).status_code == 403
    assert len(fake.seen) == 1


def test_off_and_not_loopback_answer_404_and_contact_nothing(fake):
    for url in ("", "https://192.168.1.10:8790", "http://example.com:8801"):
        assert asyncio.run(_call(_minimal_app(url), "GET", "/api/ext/container/api/host_kit/hello")).status_code == 404
        assert asyncio.run(_call(_minimal_app(url), "GET", "/api/ext/container/js/host_kit/kit.js")).status_code == 404
    assert fake.seen == []


def test_container_down_is_502_at_once(monkeypatch):
    monkeypatch.setattr(container_ext, "TRANSPORT", None)
    app = _minimal_app(f"http://127.0.0.1:{_free_port()}")
    started = time.perf_counter()
    answer = asyncio.run(_call(app, "GET", "/api/ext/container/api/host_kit/hello"))
    assert answer.status_code == 502 and answer.json() == {"detail": "container unreachable"}
    assert time.perf_counter() - started < 2.0


def test_the_event_stream_arrives_in_pieces(fake, monkeypatch):
    """The container writes its second event only after CarlEgid's client has the first: a buffered connector
    would wait forever (the test's timeout)."""
    first_delivered = asyncio.Event()

    async def events():
        yield b"data: one\n\n"
        await asyncio.wait_for(first_delivered.wait(), 5)
        yield b"data: two\n\n"

    async def handler(request: httpx.Request) -> httpx.Response:
        fake.seen.append(request)
        fake.bodies.append(await request.aread())
        return httpx.Response(200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"},
                              content=events())

    monkeypatch.setattr(container_ext, "TRANSPORT", httpx.MockTransport(handler))
    app = _minimal_app("http://127.0.0.1:8801")
    sent: list[dict] = []
    body = json.dumps({"message": "hi", "client": "host_kit"}).encode()
    stay = asyncio.Event()

    async def run() -> None:
        given = [False]

        async def receive():
            if not given[0]:
                given[0] = True
                return {"type": "http.request", "body": body, "more_body": False}
            await stay.wait()                                     # the client stays connected
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body") == b"data: one\n\n":
                first_delivered.set()

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": "/api/ext/container/api/chat", "raw_path": b"/api/ext/container/api/chat",
                 "query_string": b"", "root_path": "", "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8780),
                 "headers": [(b"host", b"127.0.0.1:8780"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode())]}
        try:
            await asyncio.wait_for(app(scope, receive, send), 10)
        finally:
            stay.set()

    asyncio.run(run())
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 200 and (b"content-type", b"text/event-stream") in start["headers"]
    pieces = [m["body"] for m in sent if m["type"] == "http.response.body" and m.get("body")]
    assert pieces == [b"data: one\n\n", b"data: two\n\n"] and fake.bodies[-1] == body


# --------------------------------------------------------------------------- #
# Real servers: plain http on a free port, and the container's self-signed https on loopback
# --------------------------------------------------------------------------- #

class Container(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_GET(self):
        payload = json.dumps(HELLO).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_plain_http_and_self_signed_https_on_loopback(tmp_path, monkeypatch):
    monkeypatch.setattr(container_ext, "TRANSPORT", None)
    plain = _serve(ThreadingHTTPServer(("127.0.0.1", 0), Container))
    try:
        answer = asyncio.run(_call(_minimal_app(f"http://127.0.0.1:{plain.server_address[1]}"), "GET",
                                   "/api/ext/container/api/host_kit/hello?protocol=1"))
        assert answer.status_code == 200 and answer.json()["compatible"] is True
    finally:
        plain.shutdown()
    if shutil.which("openssl") is None:
        pytest.skip("openssl not available for the self-signed certificate")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out",
                    str(cert), "-days", "1", "-subj", "/CN=container"], check=True, capture_output=True)
    secure = ThreadingHTTPServer(("127.0.0.1", 0), Container)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    secure.socket = context.wrap_socket(secure.socket, server_side=True)
    _serve(secure)
    try:
        port = secure.server_address[1]
        for host in ("127.0.0.1", "localhost"):
            answer = asyncio.run(_call(_minimal_app(f"https://{host}:{port}"), "GET",
                                       "/api/ext/container/api/host_kit/hello?protocol=1"))
            assert answer.status_code == 200 and answer.json()["protocol"] == 1, host
    finally:
        secure.shutdown()
    assert container_ext._verify("https://127.0.0.1:1").verify_mode == ssl.CERT_NONE
    assert container_ext._verify("http://127.0.0.1:1") is False


# --------------------------------------------------------------------------- #
# The whole application: off by default, owner only, the gate, /api/config, start-up
# --------------------------------------------------------------------------- #

def _client(address: str = "127.0.0.1") -> TestClient:
    from engine.main import create_app

    return TestClient(create_app(), client=(address, 50000))


def test_off_by_default_in_the_application(isolated_settings, fake):
    with _client() as client:
        assert client.get("/api/ext/container/api/host_kit/hello?protocol=1").status_code == 404
        assert client.get("/api/ext/container/js/host_kit/kit.js").status_code == 404
        assert "container" not in client.get("/api/config").json()
    assert fake.seen == []


def test_configured_the_owner_reaches_it_and_nobody_else(isolated_settings, fake):
    isolated_settings.extensions.container.url = "http://127.0.0.1:8801"
    with _client() as client:
        assert fake.seen == []                                      # nothing contacted at start-up
        assert client.get("/api/config").json()["container"] is True
        assert fake.seen == []                                      # nor by the configuration
        assert client.get("/api/ext/container/api/host_kit/hello?protocol=1").json() == HELLO
        client.app.dependency_overrides[get_access] = lambda: NETWORK_USER
        assert "container" not in client.get("/api/config").json()
        assert client.get("/api/ext/container/api/interlocutors").status_code == 403
        assert client.get("/api/ext/container/js/host_kit/kit.js").status_code == 200
    with _client("192.168.1.20") as client:                          # a network device without an account
        assert client.get("/api/ext/container/js/host_kit/kit.js").status_code == 200       # the gate lets it in
        assert client.get("/api/ext/container/api/interlocutors").status_code == 401        # the gate stops it
        assert client.get("/api/ext/container/js/%2e%2e/api/interlocutors").status_code == 401
        assert "container" not in client.get("/api/config").json()
    assert all(request.url.path != "/api/interlocutors" for request in fake.seen)


def test_container_down_carlegid_keeps_working(isolated_settings, monkeypatch):
    monkeypatch.setattr(container_ext, "TRANSPORT", None)
    isolated_settings.extensions.container.url = f"http://127.0.0.1:{_free_port()}"
    with _client() as client:
        answer = client.get("/api/ext/container/api/host_kit/hello?protocol=1")
        assert answer.status_code == 502 and answer.json() == {"detail": "container unreachable"}
        assert client.get("/api/health").status_code == 200 and client.get("/api/config").status_code == 200


def test_the_token_is_never_returned_or_logged(isolated_settings, fake, caplog):
    isolated_settings.extensions.container.url = "http://127.0.0.1:8801"
    isolated_settings.extensions.container.token = "host-token-never-shown"
    with caplog.at_level("DEBUG"), _client() as client:
        texts = [client.get("/api/config").text, client.get("/api/ext/container/api/host_kit/hello").text,
                 client.get("/api/ext/container/js/host_kit/kit.js").text, client.get("/openapi.json").text]
    assert not any("host-token-never-shown" in text for text in texts)
    assert "host-token-never-shown" not in caplog.text and "host-token-never-shown" not in repr(isolated_settings)
    assert fake.seen[0].headers["authorization"] == "Bearer host-token-never-shown"


ADDON_MODULES = ["engine.api.routes.integrations.container_ext", "engine.core.container_link",
                 "engine.core.settings.extensions"]
STARTUP = """
import json, sys
sys.path.insert(0, %r)
import tests.conftest
from engine.core import settings
settings.get_settings.cache_clear()
if sys.argv[1] == "configured":
    settings.get_settings().extensions.container.url = "http://127.0.0.1:8801"
from engine.main import create_app
create_app()
print(json.dumps(sorted(sys.modules)))
"""


def test_start_up_loads_the_same_modules_configured_or_not_and_only_three_of_the_add_on(tmp_path):
    """Fresh processes: the add-on's whole footprint at start-up is the route module, its rules and its settings
    section, and configuring it loads nothing more at start-up (the very same module list, byte for byte): httpx's
    client and the kit's loader wait for the first forwarded request and the owner's page."""
    import sys

    root = container_ext.__file__.rsplit("/engine/", 1)[0]
    lists = []
    for mode in ("off", "configured"):
        done = subprocess.run([sys.executable, "-c", STARTUP % root, mode], capture_output=True, text=True,
                              timeout=300, cwd=tmp_path)
        assert done.returncode == 0, done.stderr[-2000:]
        lists.append(json.loads(done.stdout.strip().splitlines()[-1]))
    assert lists[0] == lists[1]
    assert [m for m in ADDON_MODULES if m in lists[0]] == ADDON_MODULES
    assert not [m for m in lists[0] if "talk_with" in m or "host_kit" in m]
