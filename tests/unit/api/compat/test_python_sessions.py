"""
A63-10: Python sessions through /v1/responses, through the real routes with a fake model that emits the tool call and
the REAL kernel of python_session (engine/sandbox/helpers/python_kernel.py) under the real sandbox plan (bubblewrap,
network off, the session's folder the only writable one). Off by default: the routes answer 404 and the tool reaches
no model. On: two requests keep their variables, uploads and result files, a timeout and the expiry release the
kernel, another account reads nothing (404 on every route, and its code cannot open the other session's file), the
engine never follows a link left in the working folder. Skipped without bubblewrap.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from engine.api.compat import python_session_store as sessions
from engine.api.compat.responses_store import Caller
from engine.api.media_studio.jobs import GUEST
from tests.unit.api.compat.test_responses_stateful import bearer, user_key
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401  (fixture: fake models, no Ollama)
from tests.unit.llm.catalogue.test_api_compat import LOCAL_MODEL, parse_sse, text_chunks

needs_bwrap = pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap is not on this computer")
TOOL = {"type": "code_interpreter", "container": {"type": "auto"}}


def switch_on(client, **extra):
    services = client.app_ref.state.services
    services.settings.integrations.setdefault("openai_api", {}).update({"python_sessions": True, **extra})
    agent = services.settings.agent
    agent.python_executable = Path(sys.executable)          # the kernel needs only the standard library
    agent.sandbox, agent.sandbox_gpu = "task", "never"
    return services


def code_call(code: str) -> list[dict]:
    return text_chunks(calls=[{"name": "code_interpreter", "arguments": {"code": code}}])


def ask(client, code: str, answer: str = "Done.", tool=None, headers=None, **body) -> dict:
    client.fake.scripts += [code_call(code), text_chunks(answer)]
    made = client.post("/v1/responses", headers=headers or {},
                       json={"model": LOCAL_MODEL, "input": "run it", "tools": [tool or TOOL], **body})
    assert made.status_code == 200, made.text
    return made.json()


def run_item(response: dict) -> dict:
    found = [item for item in response["output"] if item["type"] == "code_interpreter_call"]
    assert len(found) == 1, response["output"]
    return found[0]


def logs(item: dict) -> str:
    return "\n".join(out["logs"] for out in item["outputs"] if out["type"] == "logs")


# --------------------------------------------------------------------------- #
# Off (the default)
# --------------------------------------------------------------------------- #

def test_off_by_default_routes_are_404_and_the_tool_reaches_no_model(app_client):
    for method, path in (("post", "/v1/python_sessions"), ("get", "/v1/python_sessions/pys_x"),
                         ("delete", "/v1/python_sessions/pys_x"), ("get", "/v1/python_sessions/pys_x/files/pyf_y")):
        assert getattr(app_client, method)(path).status_code == 404
    assert app_client.post("/v1/python_sessions/pys_x/files", files={"file": ("a.txt", b"x")}).status_code == 404
    app_client.fake.scripts = [text_chunks("ok"), text_chunks("ok")]
    with_tool = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi", "tools": [TOOL]})
    without = app_client.post("/v1/responses", json={"model": LOCAL_MODEL, "input": "hi"})
    assert with_tool.status_code == without.status_code == 200
    first, second = app_client.fake.calls
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)   # the same bytes to the model
    assert first["tools"] is None
    assert not sessions.store_for(app_client.app_ref.state.services).root.exists()


# --------------------------------------------------------------------------- #
# On: the real sandboxed kernel
# --------------------------------------------------------------------------- #

@needs_bwrap
def test_two_requests_keep_their_variables(app_client):
    services = switch_on(app_client)
    first = ask(app_client, "x = 41\nprint('set')")
    item = run_item(first)
    handle = item["container_id"]
    assert sessions.HANDLE.match(handle) and item["status"] == "completed" and logs(item) == "set"
    assert [out["type"] for out in first["output"]] == ["code_interpreter_call", "message"]
    offered = app_client.fake.calls[0]["tools"]
    assert [tool["function"]["name"] for tool in offered] == ["code_interpreter"]
    replied = app_client.fake.calls[1]["messages"]                  # the kernel's words go back to the model
    assert replied[-1] == {"role": "tool", "content": "set", "tool_name": "code_interpreter"}
    second = ask(app_client, "x + 1", tool={"type": "code_interpreter", "container": handle})
    assert logs(run_item(second)) == "42" and run_item(second)["container_id"] == handle
    # a client sending the full input back: "auto" reuses the session of its code_interpreter_call
    app_client.fake.scripts += [code_call("x * 2"), text_chunks("82")]
    events = parse_sse(app_client.post("/v1/responses", json={
        "model": LOCAL_MODEL, "tools": [TOOL], "stream": True,
        "input": [{"type": "message", "role": "user", "content": "go"}, *second["output"],
                  {"type": "message", "role": "user", "content": "double it"}]}).text)
    names = [name for name, _ in events]
    assert names.index("response.code_interpreter_call.in_progress") < names.index(
        "response.code_interpreter_call.completed") < names.index("response.completed")
    done = next(data for name, data in events if name == "response.completed")["response"]
    assert logs(run_item(done)) == "82" and run_item(done)["container_id"] == handle
    sent = app_client.fake.calls[-2]["messages"]                    # the earlier run replayed to the model
    assert any(m.get("tool_calls") and m["tool_calls"][0]["function"]["arguments"] == {"code": "x + 1"} for m in sent)
    assert {"role": "tool", "content": "42", "tool_name": "code_interpreter"} in sent
    assert len([key for key in services.kernels._kernels if key.startswith(sessions.KERNEL_PREFIX)]) == 1


@needs_bwrap
def test_uploads_and_result_files(app_client):
    switch_on(app_client)
    created = app_client.post("/v1/python_sessions", json={})
    assert created.status_code == 200, created.text
    handle = created.json()["id"]
    upload = app_client.post(f"/v1/python_sessions/{handle}/files", files={"file": ("../data.csv", b"a,b\n1,2\n")})
    assert upload.status_code == 200, upload.text
    assert upload.json()["filename"] == "data.csv" and upload.json()["source"] == "upload"
    code = ("rows = open('data.csv').read().splitlines()\n"
            "import os\nos.makedirs('out', exist_ok=True)\n"
            "open('out/result.txt', 'w').write(str(len(rows)))\nlen(rows)")
    item = run_item(ask(app_client, code, tool={"type": "code_interpreter", "container": handle}))
    assert logs(item) == "2"
    assert [f["filename"] for f in item["files"]] == ["out/result.txt"]           # the upload is not a result
    download = app_client.get(item["files"][0]["url"])
    assert download.status_code == 200 and download.content == b"2"
    assert "attachment" in download.headers["content-disposition"]
    assert download.headers["x-content-type-options"] == "nosniff"
    listed = app_client.get(f"/v1/python_sessions/{handle}").json()
    assert sorted(f["filename"] for f in listed["files"]) == ["data.csv", "out/result.txt"]
    too_big = app_client.app_ref.state.services.settings.integrations["openai_api"]
    too_big["python_sessions_upload_mb"] = 1
    refused = app_client.post(f"/v1/python_sessions/{handle}/files", files={"file": ("big.bin", b"x" * (1024 * 1024 + 1))})
    assert refused.status_code == 413
    services = app_client.app_ref.state.services
    store = sessions.store_for(services)
    record = store.get(Caller(account=GUEST), handle, sessions.session_settings(services))
    assert sorted(path.name for path in store.work(record).iterdir()) == ["data.csv", "out", "outputs"]   # nothing half-written


@needs_bwrap
def test_another_account_reads_nothing(app_client):
    switch_on(app_client)
    alice, bob = user_key(app_client, "alice"), user_key(app_client, "bob")
    handle = app_client.post("/v1/python_sessions", json={}, headers=bearer(alice)).json()["id"]
    item = run_item(ask(app_client, "open('secret.txt', 'w').write('alice only')", headers=bearer(alice),
                        tool={"type": "code_interpreter", "container": handle}))
    file_id = item["files"][0]["id"]
    assert app_client.get(item["files"][0]["url"], headers=bearer(alice)).content == b"alice only"
    for headers in (bearer(bob), {}):                               # another account; the local owner's own
        assert app_client.get(f"/v1/python_sessions/{handle}", headers=headers).status_code == 404
        assert app_client.get(f"/v1/python_sessions/{handle}/files/{file_id}", headers=headers).status_code == 404
        assert app_client.post(f"/v1/python_sessions/{handle}/files", headers=headers,
                               files={"file": ("x.txt", b"x")}).status_code == 404
        assert app_client.delete(f"/v1/python_sessions/{handle}", headers=headers).status_code == 404
        foreign = app_client.post("/v1/responses", headers=headers, json={
            "model": LOCAL_MODEL, "input": "hi", "tools": [{"type": "code_interpreter", "container": handle}]})
        assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "python_session_not_found"
    store, services = sessions.store_for(app_client.app_ref.state.services), app_client.app_ref.state.services
    record = store.get(Caller(account=next(r["account"] for r in store.records() if r["id"] == handle)), handle,
                       sessions.session_settings(services))
    secret = store.work(record) / "secret.txt"
    snoop = run_item(ask(app_client, f"open({str(secret)!r}).read()", headers=bearer(bob)))   # bob's own session
    assert snoop["status"] == "failed" and "alice only" not in logs(snoop)
    assert ("FileNotFoundError" in logs(snoop) or "PermissionError" in logs(snoop))
    assert snoop["container_id"] != handle


@needs_bwrap
def test_a_timeout_and_the_expiry_release_the_kernel(app_client):
    services = switch_on(app_client)
    services.settings.agent.command_timeout_s = 2
    store = sessions.store_for(services)
    item = run_item(ask(app_client, "import time\ntime.sleep(30)"))
    assert item["status"] == "failed" and "Timed out" in logs(item)
    kernels = services.kernels._kernels
    assert not [key for key in kernels if key.startswith(sessions.KERNEL_PREFIX)]   # killed, not left running
    handle = item["container_id"]
    services.settings.agent.command_timeout_s = 60
    assert logs(run_item(ask(app_client, "y = 7\ny", tool={"type": "code_interpreter", "container": handle}))) == "7"
    assert [key for key in kernels if key.startswith(sessions.KERNEL_PREFIX)]
    record = next(r for r in store.records() if r["id"] == handle)
    folder = store.folder(record)
    record["last_used"] -= 3600                                      # an hour without a call: past the 20 minutes
    store.save(record)
    assert app_client.get(f"/v1/python_sessions/{handle}").status_code == 404
    assert not folder.exists() and not [key for key in kernels if key.startswith(sessions.KERNEL_PREFIX)]


@needs_bwrap
def test_the_quota_and_a_plan_without_isolation(app_client):
    services = switch_on(app_client, python_sessions_max=1)
    assert app_client.post("/v1/python_sessions", json={}).status_code == 200
    assert app_client.post("/v1/python_sessions", json={}).status_code == 429
    handle = next(sessions.store_for(services).records())["id"]
    services.settings.agent.sandbox = "off"                          # limits only: never for an API caller
    item = run_item(ask(app_client, "print('should not run')", tool={"type": "code_interpreter", "container": handle}))
    assert item["status"] == "failed" and "isolation" in logs(item) and "should not run" not in logs(item)
    assert not [key for key in services.kernels._kernels if key.startswith(sessions.KERNEL_PREFIX)]


def test_the_engine_never_follows_a_link_in_the_working_folder(tmp_path):
    store = sessions.SessionStore(tmp_path / "sessions")
    record = store.create(Caller(account="a"), sessions.SessionSettings(enabled=True))
    work = store.work(record)
    (work / "kept.txt").write_text("mine")
    outside = tmp_path / "outside.txt"
    outside.write_text("not the session's")
    sessions.refresh_index(store, record)
    file_id = next(iter(record["files"]))
    (work / "kept.txt").unlink()
    os.symlink(outside, work / "kept.txt")                           # swapped by the code after the listing
    with pytest.raises(OSError):
        sessions.open_result(store, record, file_id)
    os.symlink(outside, work / "link.txt")
    assert "link.txt" not in {entry["path"] for entry in record["files"].values()} | set(sessions._scan(store, record))
    import io

    sessions.save_upload(store, record, "link.txt", io.BytesIO(b"upload"), 1024)   # the link replaced, not followed
    assert outside.read_text() == "not the session's" and (work / "link.txt").read_bytes() == b"upload"
    shutil.rmtree(work)
    os.symlink(tmp_path, work)                                       # the whole working folder made a link
    with pytest.raises(OSError):
        sessions.open_result(store, record, file_id)
    assert sessions._scan(store, record) == {}
