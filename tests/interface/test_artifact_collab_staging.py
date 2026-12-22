"""
ART-N on a staging copy (tests/interface/staging_app.py): sharing with accounts and roles, fixed-version links, save a
copy, embedding (off by default), the change highlight and folders, with three local accounts of the copy (the
owner, an editor, a viewer, plus a commenter and an outsider), through the real engine and, for what only a browser
shows, headless Chromium (docs/research/2026-12-01-artifacts_media-staging-checks.md).

  - each role's allowed and refused routes (viewer < commenter < editor < owner; an outsider gets 404);
  - a removed member is out at his next request: his signed key (frame_url) stops opening the page and the API
    answers 404;
  - a share link fixed to version 1 keeps showing it after a new version, and serves no other version;
  - Save a copy: by a member (the current version) and by a share-link visitor (the link's fixed version);
  - embedding: a share-link page framed by another site is refused while embedding is off and shown once the owner
    names that site (the browser enforces the frame-ancestors the engine sends);
  - the change highlight: the Code view's "Changes" after an editor's version, and the "Updated to v3 · n lines
    changed" note when a new version reaches the open panel;
  - folders: create by moving, list with counts, filter, "Not in a folder", empty name;
  - "Shared with you" by link (seen.py): opened, listed, dropped when the owner rotates the link.
Migration step 17 on a copy of a real database: CARLEGID_MIGRATION_DB=<a copy> (skipped without it).

Slow (a throwaway engine, about a minute): pytest --run-slow tests/interface/test_artifact_collab_staging.py.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.staging_app import call, sign_up, staging  # noqa: E402
from tests.interface.test_app_shell import _browser  # noqa: E402

pytestmark = [
    pytest.mark.slow,
    pytest.mark.ui_smoke,
    pytest.mark.skipif(sys.platform != "linux", reason="the throwaway engine is started as on Linux"),
]

TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
PAGE_V1 = "<!doctype html><title>v1</title><h1>MARK-v1</h1>"
PAGE_V2 = "<!doctype html><title>v2</title><h1>MARK-v2</h1>"
CODE_V1 = "def total(items):\n    return sum(items)\n\n\nprint(total([1, 2]))\n"
CODE_V2 = "def total(items):\n    return sum(items) + 0\n\n\nprint(total([1, 2]))\nprint('two')\n"
CODE_V3 = "def total(items):\n    return sum(items)\n"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    with staging(tmp_path_factory, "artifact_collab") as started:
        yield started


@pytest.fixture(scope="module")
def people(app):
    """Session token and id of each test account (the owner is the copy's first account)."""
    status, me = call(app, app.token, "GET", "/api/auth/me")
    assert status == 200, me
    found = {"owner": (app.token, (me.get("user") or me)["id"])}
    for name in ("editor", "commenter", "viewer", "outsider"):
        found[name] = sign_up(app, f"staging.{name}")
    return found


def _page(app, url: str, token: str | None = None) -> tuple[int, str, dict]:
    """(status, body, headers) of a page address on the artifacts origin (no redirect followed)."""
    address = url if url.startswith("http") else f"http://127.0.0.1:{app.ports['artifacts_port']}{url}"
    request = urllib.request.Request(address, headers={"Authorization": f"Bearer {token}"} if token else {})

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request, timeout=30) as answer:
            return answer.status, answer.read().decode("utf-8", "replace"), dict(answer.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace"), dict(error.headers)


def _create(app, token, kind: str, title: str, files: dict, capabilities=None) -> dict:
    status, made = call(app, token, "POST", "/api/artifacts", {
        "title": title, "kind": kind, "capabilities": capabilities,
        "files": [{"path": path, "content": text} for path, text in files.items()]})
    assert status == 200, (status, made)
    return made


def _publish(app, token, artifact_id: str, files: dict, base: int) -> tuple[int, dict]:
    return call(app, token, "PUT", f"/api/artifacts/{artifact_id}", {
        "files": [{"path": path, "content": text} for path, text in files.items()], "base_version": base})


# --------------------------------------------------------------------------- #
# Roles
# --------------------------------------------------------------------------- #

def test_each_role_gets_its_routes_and_no_more(app, people):
    owner = people["owner"][0]
    made = _create(app, owner, "page", "Roles", {"index.html": PAGE_V1}, {"comments": True})
    aid = made["id"]
    for name, role in (("editor", "editor"), ("commenter", "commenter"), ("viewer", "viewer")):
        status, listed = call(app, owner, "PUT", f"/api/artifacts/{aid}/members/{people[name][1]}", {"role": role})
        assert status == 200, listed
    assert {m["role"] for m in listed["members"]} == {"editor", "commenter", "viewer"}
    assert all("@" not in json.dumps(m) for m in listed["members"])          # display names, never e-mails

    routes = {                                       # route -> the lowest role allowed ("owner": the owner only)
        ("GET", f"/api/artifacts/{aid}", None): "viewer",
        ("GET", f"/api/artifacts/{aid}/files", None): "viewer",
        ("GET", f"/api/artifacts/{aid}/source", None): "viewer",
        ("GET", f"/api/artifacts/{aid}/export?format=html", None): "viewer",
        ("GET", f"/api/artifacts/{aid}/runtime/comments", None): "viewer",
        ("POST", f"/api/artifacts/{aid}/runtime/comments", json.dumps({"body": "A note"})): "commenter",
        ("GET", f"/api/artifacts/{aid}/members", None): "owner",
        ("POST", f"/api/artifacts/{aid}/share", json.dumps({"visibility": "shared"})): "owner",
        ("PUT", f"/api/artifacts/{aid}/link", json.dumps({"shared_version": 1})): "owner",
        ("PUT", f"/api/artifacts/{aid}/folder", json.dumps({"folder": "Staging"})): "owner",
        ("PUT", f"/api/artifacts/{aid}/members/{people['outsider'][1]}", json.dumps({"role": "viewer"})): "owner",
    }
    rank = {"outsider": 0, "viewer": 1, "commenter": 2, "editor": 3, "owner": 4}
    table: dict = {}
    for (method, path, body), needed in routes.items():
        for name in ("outsider", "viewer", "commenter", "editor"):
            status, answer = call(app, people[name][0], method, path, json.loads(body) if body else None)
            table[f"{method} {path.split(aid)[-1] or '/'} as {name}"] = status
            if rank[name] >= rank[needed]:
                assert status == 200, (method, path, name, status, answer)
            elif name == "outsider":
                assert status == 404, (method, path, name, status, answer)      # nothing of another account shows
            else:
                assert status in (403, 404), (method, path, name, status, answer)
    # publishing and restoring: the editor only (a lower role 403, the outsider 404)
    for name, wanted in (("outsider", 404), ("viewer", 403), ("commenter", 403)):
        status, _ = _publish(app, people[name][0], aid, {"index.html": PAGE_V2}, 1)
        assert status == wanted, (name, status)
    status, published = _publish(app, people["editor"][0], aid, {"index.html": PAGE_V2}, 1)
    assert status == 200 and published["current_version"] == 2, published
    second = next(entry for entry in published["versions"] if entry["version"] == 2)
    assert second.get("author_id") == people["editor"][1], second                    # who published it
    status, restored = call(app, people["editor"][0], "POST", f"/api/artifacts/{aid}/restore", {"version": 1})
    assert status == 200 and restored["current_version"] == 3, restored
    status, _ = call(app, people["viewer"][0], "POST", f"/api/artifacts/{aid}/restore", {"version": 2})
    assert status == 403
    status, _ = call(app, people["editor"][0], "DELETE", f"/api/artifacts/{aid}")
    assert status in (403, 404)                                                       # only the owner deletes
    # the "Shared with you" tab of each member, with his role
    status, shared = call(app, people["viewer"][0], "GET", "/api/artifacts?scope=with_me")
    row = next(item for item in shared["artifacts"] if item["id"] == aid)
    assert row["is_owner"] is False, row
    TABLE.update(table)


TABLE: dict = {}


def test_a_removed_member_is_out_at_his_next_request(app, people):
    owner, (viewer, viewer_id) = people["owner"][0], people["viewer"]
    made = _create(app, owner, "page", "Removal", {"index.html": PAGE_V1})
    aid = made["id"]
    call(app, owner, "PUT", f"/api/artifacts/{aid}/members/{viewer_id}", {"role": "viewer"})
    status, seen = call(app, viewer, "GET", f"/api/artifacts/{aid}")
    assert status == 200 and seen["role"] == "viewer", seen
    frame = seen["frame_url"]
    assert re.search(rf"/@\d+\.{viewer_id}\.", frame), frame                 # his own signed member key
    status, body, _ = _page(app, frame)
    assert status == 200 and "MARK-v1" in body
    status, _ = call(app, owner, "DELETE", f"/api/artifacts/{aid}/members/{viewer_id}")
    assert status == 200
    status, _, _ = _page(app, frame)                                         # the same key, the next request
    assert status == 404
    status, _ = call(app, viewer, "GET", f"/api/artifacts/{aid}")
    assert status == 404


# --------------------------------------------------------------------------- #
# Links, copies, embedding
# --------------------------------------------------------------------------- #

def test_fixed_version_link_and_save_a_copy(app, people):
    owner, (viewer, viewer_id) = people["owner"][0], people["viewer"]
    outsider = people["outsider"][0]
    made = _create(app, owner, "page", "Fixed link", {"index.html": PAGE_V1})
    aid = made["id"]
    status, shared = call(app, owner, "POST", f"/api/artifacts/{aid}/share", {"visibility": "shared"})
    assert status == 200 and shared["share_url"], shared
    link = shared["share_url"]
    status, fixed = call(app, owner, "PUT", f"/api/artifacts/{aid}/link", {"shared_version": 1})
    assert status == 200 and fixed["shared_version"] == 1, fixed
    status, _ = _publish(app, owner, aid, {"index.html": PAGE_V2}, 1)
    assert status == 200
    status, body, _ = _page(app, link)
    assert status == 200 and "MARK-v1" in body and "MARK-v2" not in body, body[:300]
    path = urllib.parse.urlparse(link).path if link.startswith("http") else link
    status, _, _ = _page(app, path.rstrip("/") + "/v/2/")                    # no other version by that link
    assert status == 404
    status, owner_view = call(app, owner, "GET", f"/api/artifacts/{aid}")
    assert "MARK-v2" in _page(app, owner_view["frame_url"])[1]               # the owner sees the latest
    # Save a copy by a share-link visitor: the link's version, a new private artifact of his own
    token = re.search(r"/@([^/]+)/", path).group(1)
    status, copied = call(app, outsider, "POST", f"/api/artifacts/{aid}/copy", {"key": token})
    assert status == 200 and copied["is_owner"] and copied["current_version"] == 1, copied
    assert copied["visibility"] == "private" and copied["id"] != aid
    status, source = call(app, outsider, "GET", f"/api/artifacts/{copied['id']}/source")
    assert "MARK-v1" in source["content"], source
    # by a member: the current version
    call(app, owner, "PUT", f"/api/artifacts/{aid}/members/{viewer_id}", {"role": "viewer"})
    status, mine = call(app, viewer, "POST", f"/api/artifacts/{aid}/copy", {})
    assert status == 200 and "MARK-v2" in call(app, viewer, "GET", f"/api/artifacts/{mine['id']}/source")[1]["content"]
    # without a link or a role: nothing
    status, _ = call(app, outsider, "POST", f"/api/artifacts/{aid}/copy", {})
    assert status == 404
    # "Shared with you" by link (seen.py): opened, listed, dropped when the owner rotates the link
    status, opened = call(app, outsider, "POST", "/api/artifacts/shared", {"link": link})
    assert status == 200, opened
    listed = call(app, outsider, "GET", "/api/artifacts?scope=with_me")[1]["artifacts"]
    assert any(item["id"] == aid for item in listed), listed
    call(app, owner, "POST", f"/api/artifacts/{aid}/share", {"visibility": "shared", "rotate": True})
    listed = call(app, outsider, "GET", "/api/artifacts?scope=with_me")[1]["artifacts"]
    assert not any(item["id"] == aid for item in listed), listed


def _frame_ancestors(headers: dict) -> str:
    policy = next((value for name, value in headers.items() if name.lower() == "content-security-policy"), "")
    found = re.search(r"frame-ancestors ([^;]+)", policy)
    return found.group(1).strip() if found else ""


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        launched = _browser(p)
        yield launched
        launched.close()


class _Embedder(BaseHTTPRequestHandler):
    """Another site on this computer: its page frames the address given in ?src= (loopback, so Chrome's Local
    Network Access checks, which refuse a public site framing a local address, play no part)."""

    def do_GET(self):  # noqa: N802 - the http.server name
        src = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("src", [""])[0]
        body = f"<!doctype html><title>blog</title><iframe id='f' src='{html.escape(src)}'></iframe>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def embedder():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Embedder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _embedded(browser, app, site: str, link: str) -> tuple[bool, list[str]]:
    """Whether a page of `site` shows the share link in its <iframe> (the browser decides by the frame-ancestors
    the engine sent), and what the page logged."""
    context = browser.new_context()
    notes: list[str] = []
    address = link if link.startswith("http") else f"http://127.0.0.1:{app.ports['artifacts_port']}{link}"
    try:
        page = context.new_page()
        page.on("console", lambda message: message.type == "error" and notes.append(message.text))
        page.on("requestfailed", lambda request: notes.append(f"failed {request.url[:80]}: {request.failure}"))
        page.goto(f"{site}/blog?src={urllib.parse.quote(address, safe='')}")
        page.wait_for_timeout(1500)
        try:
            shown = "MARK-v1" in page.frame_locator("#f").locator("body").inner_text(timeout=2000)
        except playwright.Error as error:
            notes.append(str(error)[:200])
            shown = False
        notes.append("frames: " + json.dumps([frame.url[:60] for frame in page.frames]))
    finally:
        context.close()
    return shown, notes


def test_embedding_is_off_until_the_owner_names_the_site(app, people, browser, embedder):
    owner = people["owner"][0]
    made = _create(app, owner, "page", "Embed", {"index.html": PAGE_V1})
    aid = made["id"]
    link = call(app, owner, "POST", f"/api/artifacts/{aid}/share", {"visibility": "shared"})[1]["share_url"]
    assert made["embed"] is False
    status, body, headers = _page(app, link)
    assert status == 200 and embedder not in _frame_ancestors(headers), headers
    shown, errors = _embedded(browser, app, embedder, link)
    assert not shown, errors                       # the same page shows it below, once the site is named
    assert any("ERR_BLOCKED_BY_RESPONSE" in note for note in errors), errors   # refused by its frame-ancestors
    blocked_notes = errors
    status, refused = call(app, owner, "PUT", f"/api/artifacts/{aid}/link", {"embed": True})     # no site named
    assert status == 400, refused
    status, on = call(app, owner, "PUT", f"/api/artifacts/{aid}/link", {"embed": True, "embed_origins": [embedder]})
    assert status == 200 and on["embed"] and on["embed_origins"] == [embedder], on
    status, _, headers = _page(app, link)
    assert embedder in _frame_ancestors(headers), headers
    shown, errors = _embedded(browser, app, embedder, link)
    assert shown, errors
    status, editor_try = call(app, people["editor"][0], "PUT", f"/api/artifacts/{aid}/link", {"embed": False})
    assert status in (403, 404)
    status, off = call(app, owner, "PUT", f"/api/artifacts/{aid}/link", {"embed": False})
    assert status == 200 and not off["embed"]
    assert not _embedded(browser, app, embedder, link)[0]
    EMBED.update({"off": blocked_notes[-2:], "on": shown})


# --------------------------------------------------------------------------- #
# The change highlight, folders
# --------------------------------------------------------------------------- #

def test_change_highlight_in_the_viewer(app, people, browser):
    owner, editor = people["owner"][0], people["editor"]
    made = _create(app, owner, "code", "Changes", {"snippet.py": CODE_V1})
    aid = made["id"]
    call(app, owner, "PUT", f"/api/artifacts/{aid}/members/{editor[1]}", {"role": "editor"})
    status, _ = _publish(app, editor[0], aid, {"snippet.py": CODE_V2}, 1)
    assert status == 200
    status, diff = call(app, owner, "GET", f"/api/artifacts/{aid}/versions/2/diff?against=1")
    assert status == 200, diff
    context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
    context.add_init_script(f"""
      // the interface loads more modules than the default resource-timing buffer (250) keeps
      try {{ performance.setResourceTimingBufferSize(5000); }} catch (_) {{}}
      try {{
        localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(owner)});
        localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({json.dumps(SEEN)}));
      }} catch (_) {{}}
    """)
    errors: list[str] = []
    try:
        page = context.new_page()
        page.on("console", lambda message: message.type == "error" and errors.append(message.text))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(app.base_url + f"#/artifacts/{aid}")
        page.wait_for_selector(f"iframe.artifact-frame[src*='{aid}']", timeout=30000)
        page.keyboard.press("Control+.")                                    # Preview -> Code
        page.wait_for_selector(".artifact-changes-toggle", timeout=15000)
        page.click(".artifact-changes-toggle")
        page.wait_for_selector(".artifact-changes .artifact-code-line.change-add")
        added = page.locator(".artifact-changes .change-add").count()
        removed = page.locator(".artifact-changes .change-del").count()
        stats = page.eval_on_selector_all(".artifact-change-stat", "(nodes) => nodes.map((n) => n.textContent)")
        assert (added, removed) == (2, 1) and stats == ["+2", "−1"], (added, removed, stats)
        # a new version reaching the open panel (what a chat publish does: artifact_card.js -> showLatest)
        status, _ = _publish(app, owner, aid, {"snippet.py": CODE_V3}, 2)
        assert status == 200
        viewer_module = page.evaluate("""() => performance.getEntriesByType("resource").map((e) => e.name)
          .find((name) => /\\/artifact_viewer\\.js(\\?|$)/.test(name))""")
        assert viewer_module, "artifact_viewer.js not loaded"
        page.evaluate("(url) => import(url).then((m) => m.showLatest(null, %s, 3))" % json.dumps(aid), viewer_module)
        note = page.wait_for_selector(".artifact-change-note", timeout=15000).inner_text()
        assert "Updated to v3" in note and "6 lines changed" in note, note       # 1 added, 5 removed
        CHANGES.update({"diff_api": {k: diff.get(k) for k in ("added", "removed")}, "code_view": [added, removed],
                        "note": note.replace("\n", " ")})
        page.wait_for_timeout(500)
        assert not errors, errors
    finally:
        context.close()


CHANGES: dict = {}
EMBED: dict = {}


def test_folders(app, people):
    owner, viewer = people["owner"][0], people["viewer"][0]
    ids = [_create(app, owner, "page", f"Folder {n}", {"index.html": PAGE_V1})["id"] for n in range(3)]
    for aid, folder in zip(ids, ("Clients", "Clients", "  Drafts/2026  ")):
        status, moved = call(app, owner, "PUT", f"/api/artifacts/{aid}/folder", {"folder": folder})
        assert status == 200, moved
    assert moved["folder"] == "Drafts 2026"                                   # "/" and spaces cleaned
    status, folders = call(app, owner, "GET", "/api/artifacts/folders")
    counts = {item["name"]: item["count"] for item in folders["folders"]}
    assert counts == {"Clients": 2, "Drafts 2026": 1}, counts
    listed = {item["id"] for item in call(app, owner, "GET", "/api/artifacts?folder=Clients")[1]["artifacts"]}
    assert listed == set(ids[:2]), listed
    none = {item["id"] for item in call(app, owner, "GET", "/api/artifacts?folder=")[1]["artifacts"]}
    assert not none & set(ids)
    status, _ = call(app, owner, "PUT", f"/api/artifacts/{ids[2]}/folder", {"folder": ""})   # out of the folder
    assert status == 200 and "Drafts 2026" not in {f["name"] for f in call(app, owner, "GET", "/api/artifacts/folders")[1]["folders"]}
    assert call(app, viewer, "GET", "/api/artifacts/folders")[1]["folders"] == []           # his own folders only
    status, _ = call(app, viewer, "PUT", f"/api/artifacts/{ids[0]}/folder", {"folder": "Mine"})
    assert status == 404
    if os.environ.get("CARLEGID_STAGING_REPORT"):
        Path(os.environ["CARLEGID_STAGING_REPORT"]).write_text(json.dumps({"roles": TABLE, "changes": CHANGES, "embed": EMBED},
                                                                          indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Migration step 17 on a copy of a real database
# --------------------------------------------------------------------------- #

STEP_17_COLUMNS = {"artifacts": ("folder", "shared_version", "embed", "embed_origins"), "artifact_versions": ("author_id",)}


def _columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def test_migration_17_on_a_copy_of_a_real_database(tmp_path):
    """Step 17 taken off a copy (its table dropped, its columns dropped, the version set to 16) and the engine's
    migrations run again: the table and columns are back with their defaults, every row kept, and a second run
    changes nothing. The copy is made by the caller (sqlite3 backup of a read-only open); never the live file."""
    given = os.environ.get("CARLEGID_MIGRATION_DB", "")
    if not given:
        pytest.skip("CARLEGID_MIGRATION_DB (a copy of a real database) not given")
    from engine.storage.main_migrations import MAIN_STEPS
    from engine.storage.migrations import migrate, user_version

    copy = tmp_path / "copy.sqlite3"
    shutil.copy2(given, copy)
    connection = sqlite3.connect(copy, isolation_level=None)
    try:
        latest = len(MAIN_STEPS)
        assert user_version(connection) == latest, user_version(connection)
        before = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("artifacts", "artifact_versions", "artifact_members", "conversations", "messages")}
        connection.execute("DROP TABLE artifact_members")
        for table, names in STEP_17_COLUMNS.items():
            for name in names:
                connection.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
        connection.execute("PRAGMA user_version = 16")
        # an artifact saved by a version-16 engine (the columns it knew), so the step has a row to give defaults to
        connection.execute(
            "INSERT INTO artifacts (id, user_id, title, description, icon, kind, visibility, share_token, "
            "current_version, created_at, updated_at, conversation_id, capabilities) VALUES "
            "('0' || hex(randomblob(15)), NULL, 'Old', '', '', 'page', 'private', NULL, 1, '2026-11-14T00:00:00+00:00', "
            "'2026-11-14T00:00:00+00:00', NULL, NULL)")
        before["artifacts"] += 1
        started = time.monotonic()
        assert migrate(connection, MAIN_STEPS, "main") == latest
        seconds = time.monotonic() - started
        assert user_version(connection) == latest
        for table, names in STEP_17_COLUMNS.items():
            assert set(names) <= _columns(connection, table), table
        after = {table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in before}
        assert after == {**before, "artifact_members": 0}, (before, after)
        assert connection.execute("SELECT COUNT(*) FROM artifacts WHERE folder != '' OR embed != 0 "
                                  "OR shared_version IS NOT NULL").fetchone()[0] == 0     # the defaults
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        schema = connection.execute("SELECT group_concat(sql, ';') FROM sqlite_master").fetchone()[0]
        assert migrate(connection, MAIN_STEPS, "main") == latest                 # idempotent: nothing more
        assert connection.execute("SELECT group_concat(sql, ';') FROM sqlite_master").fetchone()[0] == schema
        report = os.environ.get("CARLEGID_STAGING_REPORT_MIGRATION")
        if report:
            Path(report).write_text(json.dumps({"version": latest, "rows": before, "steps_17_to_latest_s":
                                                round(seconds, 3)}, indent=1), encoding="utf-8")
    finally:
        connection.close()
