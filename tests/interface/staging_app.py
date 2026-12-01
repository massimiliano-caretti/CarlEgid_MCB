"""
A staging copy of CarlEgid for the browser checks that write (artifacts, accounts, shares): the smoke app
(tests/interface/smoke_app.py: the export tree copied, its own empty data folder, the fake Ollama, the engine offline)
started either in a scratch folder on free ports (a normal test run) or, when CARLEGID_STAGING_DIR is set, in that
folder on the staging ports 8783-8785 while holding the staging lock (one staging instance at a time on this computer):

    CARLEGID_STAGING_DIR=<scratch>/staging_artifacts CARLEGID_STAGING_LOCK=<scratch>/staging.lock \\
        python -m pytest --run-slow tests/interface/test_artifacts_staging.py

The live app (8780-8782), its data and its settings are never touched; the staging copy is stopped at the end.

    with staging(tmp_path_factory, "artifacts") as app:     # a SmokeApp, the owner signed in (app.token)
        ...
    sign_up(app, "staging.editor")                           # another local account: its session token
    call(app, token, "GET", "/api/artifacts")                # (status, body) as that account
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from tests.integration.fresh_install.fresh_session import PASSWORD
from tests.interface.smoke_app import SmokeApp

STAGING_PORTS = {"engine_port": 8783, "interface_port": 8784, "artifacts_port": 8785}
LOCK_WAIT_S = 600


@contextlib.contextmanager
def _lock(path: str):
    if not path:
        yield
        return
    with open(path, "a+") as handle:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"another staging copy holds {path}") from None
                time.sleep(2)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


@contextlib.contextmanager
def staging(tmp_path_factory, name: str):
    """The staging copy, started; stopped (and its folder left for reading) at the end."""
    folder = os.environ.get("CARLEGID_STAGING_DIR", "")
    with _lock(os.environ.get("CARLEGID_STAGING_LOCK", "") if folder else ""):
        if folder:
            base = Path(folder) / name
            shutil.rmtree(base, ignore_errors=True)      # the previous run's copy of this check, never anything else
            base.mkdir(parents=True)
            app = SmokeApp(base, STAGING_PORTS)
        else:
            app = SmokeApp(tmp_path_factory.mktemp(f"staging {name}"))
        try:
            app.start()
            yield app
        finally:
            app.stop()


def call(app: SmokeApp, token: str | None, method: str, path: str, body: dict | None = None,
         headers: dict | None = None) -> tuple[int, dict]:
    """(HTTP status, JSON body) of one API call as the account of `token` (None: no session)."""
    sent = {"Content-Type": "application/json", **(headers or {})}
    if token:
        sent["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{app.base_url.rstrip('/')}{path}", method=method, headers=sent,
                                     data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            data, status = answer.read(), answer.status
    except urllib.error.HTTPError as error:
        data, status = error.read(), error.code
    try:
        return status, (json.loads(data) if data else {})
    except ValueError:
        return status, {"text": data[:300].decode("utf-8", "replace")}


def sign_up(app: SmokeApp, username: str) -> tuple[str, str]:
    """(session token, user id) of a new local account (an ordinary user: the owner is the first account)."""
    status, body = call(app, None, "POST", "/api/auth/register",
                        {"username": username, "password": PASSWORD, "display_name": username.split(".")[-1].title()})
    assert status == 200, (status, body)
    return body["token"], body["user"]["id"]
