"""
The HTTP side of the native connectors (engine/integrations/connectors/rest.py), offline: every request goes to an
httpx.MockTransport that records it. Requests are built as the official API references say (paths, query, body,
credential header), the credential never reaches the model's text, only the catalogue's origins are reached, cloud
services only over https, OAuth refresh records are exchanged once and again after a 401.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from engine.integrations.connectors import catalog
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.rest import MAX_BYTES, RestRunner
from engine.integrations.connectors.spec import ConnectorError
from engine.integrations.connectors.webdav import list_folder, parse_multistatus

TOKEN = "tok_" + "Q7w8E9r0T1y2U3i4" * 2


class Recorder:
    def __init__(self, answer=None):
        self.requests: list[httpx.Request] = []
        self.answer = answer or (lambda request: httpx.Response(200, json={"results": [], "next_cursor": None}))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def runner(name, tmp_path, monkeypatch, recorder, secret=TOKEN, **config) -> RestRunner:
    service = ServiceConfig(name=name, enabled=True, **config)
    if secret is not None:
        monkeypatch.setenv(service.env_var, secret)
    else:
        monkeypatch.delenv(service.env_var, raising=False)
    return RestRunner(catalog.get(name), service, Credential(service, tmp_path), transport=recorder.transport)


def call(rest: RestRunner, operation: str, **arguments):
    return asyncio.run(rest.call(rest.spec.operation(operation), arguments))


def test_todoist_filter_is_one_get_with_the_bearer_token(tmp_path, monkeypatch):
    recorder = Recorder()
    rest = runner("todoist", tmp_path, monkeypatch, recorder)
    assert call(rest, "filter", query="today | overdue", limit=5) == {"results": [], "next_cursor": None}
    request = recorder.requests[0]
    assert request.method == "GET" and request.url.host == "api.todoist.com"
    assert request.url.path == "/api/v1/tasks/filter"
    assert dict(request.url.params) == {"query": "today | overdue", "limit": "5"}
    assert request.headers["authorization"] == f"Bearer {TOKEN}"


def test_a_write_posts_its_json_body_and_path_values_are_one_segment(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(204))
    rest = runner("todoist", tmp_path, monkeypatch, recorder)
    with pytest.raises(ConnectorError, match="identifier"):
        call(rest, "task_close", task_id="a/../b")                # an identifier: never a path of its own
    assert recorder.requests == []
    assert call(rest, "task_close", task_id="6X7rM8") == {"ok": True, "status": 204}
    assert recorder.requests[0].url.raw_path == b"/api/v1/tasks/6X7rM8/close"
    call(rest, "task_create", content="Buy milk", priority=2)
    created = recorder.requests[1]
    assert created.method == "POST" and json.loads(created.content) == {"content": "Buy milk", "priority": 2}


def test_free_text_path_values_stay_one_segment(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, json={"values": []}))
    rest = runner("google", tmp_path, monkeypatch, recorder)
    call(rest, "sheet_values", spreadsheet_id="1AbC_d-9", range="Q1 Data!A1:C9/..")
    assert recorder.requests[0].url.raw_path.endswith(b"/values/Q1%20Data%21A1%3AC9%2F..")
    for bad in ("..", ".", "A1\nB2"):
        with pytest.raises(ConnectorError, match="not a usable path value"):
            call(rest, "sheet_values", spreadsheet_id="1AbC_d-9", range=bad)
    assert len(recorder.requests) == 1


def test_errors_name_the_status_and_never_echo_the_credential(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(401, text=f"invalid token {TOKEN}"))
    rest = runner("todoist", tmp_path, monkeypatch, recorder)
    with pytest.raises(ConnectorError) as error:
        call(rest, "projects")
    assert error.value.kind == "refused" and "HTTP 401" in str(error.value)
    assert TOKEN not in str(error.value) and "***" in str(error.value)


def test_no_credential_is_refused_before_any_request(tmp_path, monkeypatch):
    recorder = Recorder()
    rest = runner("todoist", tmp_path, monkeypatch, recorder, secret=None)
    with pytest.raises(ConnectorError) as error:
        call(rest, "projects")
    assert error.value.kind == "refused" and "CARLEGID_CONNECTOR_TODOIST" in str(error.value)
    assert recorder.requests == []


def test_query_credentials_basic_auth_and_custom_prefixes(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, json=[]))
    trello = runner("trello", tmp_path, monkeypatch, recorder, account="the-api-key")
    call(trello, "boards")
    assert recorder.requests[-1].url.params["key"] == "the-api-key"
    assert recorder.requests[-1].url.params["token"] == TOKEN
    nextcloud = runner("nextcloud", tmp_path, monkeypatch, recorder, url="https://cloud.example.org", account="max")
    call(nextcloud, "notes")
    assert recorder.requests[-1].headers["authorization"].startswith("Basic ")
    assert recorder.requests[-1].url.path == "/index.php/apps/notes/api/v1/notes"
    clickup = runner("clickup", tmp_path, monkeypatch, recorder)
    call(clickup, "workspaces")
    assert recorder.requests[-1].headers["authorization"] == TOKEN               # ClickUp: no "Bearer"
    proxmox = runner("proxmox", tmp_path, monkeypatch, recorder, url="https://pve.lan:8006")
    call(proxmox, "nodes")
    assert recorder.requests[-1].headers["authorization"] == f"PVEAPIToken={TOKEN}"


def test_the_result_key_and_the_size_limit(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, json={"data": [{"gid": "1"}]}))
    asana = runner("asana", tmp_path, monkeypatch, recorder)
    assert call(asana, "workspaces") == [{"gid": "1"}]
    recorder.answer = lambda request: httpx.Response(200, content=b"x" * (MAX_BYTES + 10))
    with pytest.raises(ConnectorError, match="larger than"):
        call(asana, "workspaces")


def test_only_the_catalogues_origins_and_https_for_cloud_services(tmp_path, monkeypatch):
    rest = runner("todoist", tmp_path, monkeypatch, Recorder())
    assert asyncio.run(rest._check("https://api.todoist.com/api/v1/tasks")) is None
    assert "not the connector's service" in asyncio.run(rest._check("https://evil.example/api/v1/tasks"))
    assert asyncio.run(rest._check("http://api.todoist.com/api/v1/tasks")) is not None      # another origin
    assert "credentials" in asyncio.run(rest._check("https://user:pw@api.todoist.com/x"))
    nextcloud = runner("nextcloud", tmp_path, monkeypatch, Recorder(), url="http://192.168.1.10:8080", account="m")
    assert asyncio.run(nextcloud._check("http://192.168.1.10:8080/remote.php/dav/files/m/")) is None
    assert asyncio.run(nextcloud._check("http://192.168.1.11:8080/x")) is not None


def test_a_self_hosted_connector_needs_its_address(tmp_path, monkeypatch):
    rest = runner("paperless", tmp_path, monkeypatch, Recorder())
    with pytest.raises(ConnectorError, match="no address"):
        call(rest, "tags")


def test_oauth_refresh_record_gets_an_access_token_and_refreshes_after_a_401(tmp_path, monkeypatch):
    record = json.dumps({"client_id": "cid", "client_secret": "csecret-123456", "refresh_token": "rtok-123456"})
    issued = iter(["access-one-12345", "access-two-12345"])
    seen_api = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            form = dict(item.split("=") for item in request.content.decode().split("&"))
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "rtok-123456"
            return httpx.Response(200, json={"access_token": next(issued), "expires_in": 3600, "token_type": "Bearer"})
        seen_api.append(request.headers["authorization"])
        return httpx.Response(401 if len(seen_api) == 1 else 200, json={"files": []})

    recorder = Recorder(answer)
    rest = runner("google", tmp_path, monkeypatch, recorder, secret=record)
    assert call(rest, "drive_search", text="budget 2026") == {"files": []}
    assert seen_api == ["Bearer access-one-12345", "Bearer access-two-12345"]
    drive = [request for request in recorder.requests if request.url.host == "www.googleapis.com"][0]
    assert drive.url.params["q"] == "trashed = false and fullText contains 'budget 2026'"


def test_gmail_drafts_are_raw_rfc822_and_dropbox_content_calls_use_their_header(tmp_path, monkeypatch):
    import base64

    recorder = Recorder(lambda request: httpx.Response(200, json={"id": "d1"}))
    google = runner("google", tmp_path, monkeypatch, recorder)
    call(google, "gmail_draft", to=["a@example.org"], subject="Hi", body="Hello")
    raw = json.loads(recorder.requests[-1].content)["message"]["raw"]
    message = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    assert "To: a@example.org" in message and "Subject: Hi" in message
    assert recorder.requests[-1].url.path == "/gmail/v1/users/me/drafts"
    with pytest.raises(ConnectorError, match="at least one address"):
        call(google, "gmail_draft", to=[], subject="x")
    recorder.answer = lambda request: httpx.Response(200, text="file text", headers={"content-type": "application/octet-stream"})
    dropbox = runner("dropbox", tmp_path, monkeypatch, recorder)
    assert call(dropbox, "read_text", path="/notes.txt") == "file text"
    request = recorder.requests[-1]
    assert request.url.host == "content.dropboxapi.com" and request.content == b""
    assert json.loads(request.headers["dropbox-api-arg"]) == {"path": "/notes.txt"}


def test_raw_paths_refuse_parent_steps_and_jenkins_folders_become_job_paths(tmp_path, monkeypatch):
    recorder = Recorder(lambda request: httpx.Response(200, json={}))
    nextcloud = runner("nextcloud", tmp_path, monkeypatch, recorder, url="https://cloud.example.org", account="max")
    with pytest.raises(ConnectorError, match="not allowed"):
        call(nextcloud, "file_read", path="docs/../../etc")
    jenkins = runner("jenkins", tmp_path, monkeypatch, recorder, url="http://ci.lan:8080", account="max")
    call(jenkins, "job", job="team/app")
    assert recorder.requests[-1].url.path == "/job/team/job/app/api/json"


def test_docker_talks_to_its_socket_and_reads_the_multiplexed_log_stream(tmp_path, monkeypatch):
    frames = b"\x01\x00\x00\x00\x00\x00\x00\x06hello\n" + b"\x02\x00\x00\x00\x00\x00\x00\x04err\n"
    recorder = Recorder(lambda request: httpx.Response(200, content=frames))
    docker = runner("docker", tmp_path, monkeypatch, recorder, secret=None, url="unix:///var/run/docker.sock")
    assert call(docker, "logs", container="web", tail=50) == "hello\nerr\n"
    request = recorder.requests[0]
    assert request.url.host == "localhost" and request.url.path == "/containers/web/logs"
    assert request.url.params["tail"] == "50" and "authorization" not in request.headers


def test_webdav_listing_parses_the_multistatus(tmp_path, monkeypatch):
    body = (b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
            b'<d:response><d:href>/remote.php/dav/files/max/Docs/</d:href><d:propstat><d:prop><d:resourcetype>'
            b'<d:collection/></d:resourcetype></d:prop></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/max/Docs/a%20b.txt</d:href><d:propstat><d:prop>'
            b'<d:getcontentlength>12</d:getcontentlength><d:getcontenttype>text/plain</d:getcontenttype>'
            b'<d:resourcetype/></d:prop></d:propstat></d:response>'
            b'<d:response><d:href>/remote.php/dav/files/max/Docs/Sub/</d:href><d:propstat><d:prop><d:resourcetype>'
            b'<d:collection/></d:resourcetype></d:prop></d:propstat></d:response></d:multistatus>')
    recorder = Recorder(lambda request: httpx.Response(207, content=body))
    nextcloud = runner("nextcloud", tmp_path, monkeypatch, recorder, url="https://cloud.example.org", account="max")
    result = asyncio.run(list_folder(nextcloud, nextcloud.spec.operation("files_list"), {"path": "Docs"}))
    assert [(entry["name"], entry["folder"], entry["size"]) for entry in result["entries"]] == [
        ("a b.txt", False, 12), ("Sub", True, None)]
    request = recorder.requests[0]
    assert request.method == "PROPFIND" and request.headers["depth"] == "1"
    assert request.url.path == "/remote.php/dav/files/max/Docs/"
    with pytest.raises(ConnectorError):
        parse_multistatus(b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', "/")
