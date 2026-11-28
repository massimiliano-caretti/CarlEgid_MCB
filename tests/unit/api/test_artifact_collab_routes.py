"""
Sharing and collaboration through the real engine, under the response-contract guard (members.py, collab.py,
routes/files/artifact_collab.py): an artifact shared with an account as viewer / commenter / editor, what each role may
do in the API, the page and the runtime, and revocation closing all of it at once; a share link fixed to one version;
embedding the share link (off by default, then only the named sites); folders; "Save a copy".
"""

from __future__ import annotations

from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_artifacts_origin import _get, _origin_client
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

PAGE = {"title": "Plan", "kind": "page", "capabilities": {"comments": True},
        "files": [{"path": "index.html", "content": "<h1>one</h1>"}]}
TWO = {"files": [{"path": "index.html", "content": "<h1>two</h1>"}], "label": "second"}


def _user_id(client, headers) -> str:
    return _ok(client.get("/api/auth/me", headers=headers))["user"]["id"]


def _setup(client):
    ada, maxi, eve = _register(client, "ada"), _register(client, "maxi"), _register(client, "eve")
    made = _ok(client.post("/api/artifacts", json=PAGE, headers=ada))
    return ada, maxi, eve, made, _user_id(client, maxi)


def _comment(client, artifact_id, headers):
    return client.post(f"/api/artifacts/{artifact_id}/runtime/comments", json={"body": "nice"}, headers=headers)


def test_each_role_and_revocation(isolated_settings):
    with _client() as client:
        ada, maxi, eve, made, maxi_id = _setup(client)
        aid = made["id"]
        people = _ok(client.get(f"/api/artifacts/{aid}/members", headers=ada))
        assert people["members"] == [] and people["candidates"] == [] and people["found"] == []    # nobody known yet
        found = _ok(client.get(f"/api/artifacts/{aid}/members", params={"find": "MAXI"}, headers=ada))["found"]
        assert [p["user_id"] for p in found] == [maxi_id] and all("@" not in p["display_name"] for p in found)
        assert _ok(client.get(f"/api/artifacts/{aid}/members", params={"find": "max"}, headers=ada))["found"] == []
        assert client.get(f"/api/artifacts/{aid}/members", headers=maxi).status_code == 404     # owner only
        assert client.get(f"/api/artifacts/{aid}", headers=maxi).status_code == 404             # not shared yet

        # viewer: reads, opens the page (opaque), lists it, cannot comment nor publish
        listed = _ok(client.put(f"/api/artifacts/{aid}/members/{maxi_id}", json={"role": "viewer"}, headers=ada))
        assert [(m["user_id"], m["role"]) for m in listed["members"]] == [(maxi_id, "viewer")]
        record = _ok(client.get(f"/api/artifacts/{aid}", headers=maxi))
        assert record["role"] == "viewer" and record["is_owner"] is False and record["owner_name"] == "ada"
        assert record["share_url"] == "" and record["view_url"].count(".") == 2              # his own member key
        assert _ok(client.get(f"/api/artifacts/{aid}/source", headers=maxi))["content"] == "<h1>one</h1>"
        rows = _ok(client.get("/api/artifacts", params={"scope": "with_me"}, headers=maxi))["artifacts"]
        assert [(r["id"], r["role"], r["owner_name"]) for r in rows] == [(aid, "viewer", "ada")]
        pages = _origin_client(client.app)
        page = _get(pages, record["view_url"])
        assert page.status_code == 200 and page.headers["content-security-policy"].startswith("sandbox allow-scripts")
        assert client.put(f"/api/artifacts/{aid}", json=TWO, headers=maxi).status_code == 403
        assert _comment(client, aid, maxi).status_code == 403
        assert client.post(f"/api/artifacts/{aid}/share", json={"visibility": "shared"}, headers=maxi).status_code == 404
        assert client.get(f"/api/artifacts/{aid}", headers=eve).status_code == 404            # another account

        # commenter: comments, still no publish
        _ok(client.put(f"/api/artifacts/{aid}/members/{maxi_id}", json={"role": "commenter"}, headers=ada))
        assert _comment(client, aid, maxi).status_code == 200
        assert client.post(f"/api/artifacts/{aid}/runtime/publish", json={"files": {"index.html": "x"}},
                           headers=maxi).status_code == 403

        # editor: publishes (panel and page) and restores; never declarations, folder, sharing or deleting
        _ok(client.put(f"/api/artifacts/{aid}/members/{maxi_id}", json={"role": "editor"}, headers=ada))
        updated = _ok(client.put(f"/api/artifacts/{aid}", json=TWO, headers=maxi))
        assert updated["current_version"] == 2 and updated["versions"][0]["author_id"] == maxi_id
        assert _ok(client.post(f"/api/artifacts/{aid}/runtime/publish", json={"files": {"index.html": "<p>3</p>"}},
                               headers=maxi))["version"] == 3
        assert _ok(client.post(f"/api/artifacts/{aid}/restore", json={"version": 1}, headers=maxi))["current_version"] == 4
        assert client.put(f"/api/artifacts/{aid}", json={"files": [], "capabilities": {"db": True}},
                          headers=maxi).status_code == 403
        assert client.put(f"/api/artifacts/{aid}/folder", json={"folder": "x"}, headers=maxi).status_code == 404
        assert client.delete(f"/api/artifacts/{aid}", headers=maxi).status_code == 404
        assert client.put(f"/api/artifacts/{aid}/members/{maxi_id}", json={"role": "owner"},
                          headers=ada).status_code == 400
        assert client.put(f"/api/artifacts/{aid}/members/{_user_id(client, ada)}", json={"role": "viewer"},
                          headers=ada).status_code == 400

        # revoked: the record, the list, his key on the page and the runtime close at once
        assert _ok(client.delete(f"/api/artifacts/{aid}/members/{maxi_id}", headers=ada))["members"] == []
        assert client.get(f"/api/artifacts/{aid}", headers=maxi).status_code == 404
        assert _ok(client.get("/api/artifacts", params={"scope": "everything"}, headers=maxi))["artifacts"] == []
        assert _get(pages, record["view_url"]).status_code == 404
        assert _comment(client, aid, maxi).status_code == 404


def test_a_member_leaves_from_his_list(isolated_settings):
    with _client() as client:
        ada, maxi, _eve, made, maxi_id = _setup(client)
        _ok(client.put(f"/api/artifacts/{made['id']}/members/{maxi_id}", json={"role": "viewer"}, headers=ada))
        assert _ok(client.delete(f"/api/artifacts/shared/{made['id']}", headers=maxi)) == {"forgotten": True}
        assert _ok(client.get(f"/api/artifacts/{made['id']}/members", headers=ada))["members"] == []
        assert _ok(client.get(f"/api/artifacts/{made['id']}", headers=ada))["current_version"] == 1   # untouched


def test_a_link_fixed_to_one_version(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/artifacts", json=PAGE))
        aid = made["id"]
        _ok(client.put(f"/api/artifacts/{aid}", json=TWO))
        link = _ok(client.post(f"/api/artifacts/{aid}/share", json={"visibility": "shared"}))["share_url"]
        pages = _origin_client(client.app, client=("192.168.1.50", 50002))
        assert "two" in _get(pages, link).text
        fixed = _ok(client.put(f"/api/artifacts/{aid}/link", json={"shared_version": 1}))
        assert fixed["shared_version"] == 1
        assert "one" in _get(pages, link).text and _get(pages, link + "v/2/").status_code == 404
        assert _get(pages, link + "v/1/").status_code == 200
        assert "two" in _get(pages, _ok(client.get(f"/api/artifacts/{aid}"))["view_url"]).text   # the owner: latest
        assert client.put(f"/api/artifacts/{aid}/link", json={"shared_version": 9}).status_code == 404
        assert _ok(client.put(f"/api/artifacts/{aid}/link", json={"shared_version": None}))["shared_version"] is None
        assert "two" in _get(pages, link).text


def test_embedding_is_off_until_the_owner_turns_it_on(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/artifacts", json=PAGE))
        aid = made["id"]
        link = _ok(client.post(f"/api/artifacts/{aid}/share", json={"visibility": "shared"}))["share_url"]
        pages = _origin_client(client.app, client=("192.168.1.50", 50002))
        ancestors = lambda url: _get(pages, url).headers["content-security-policy"].split("frame-ancestors ")[1]
        assert made["embed"] is False and ancestors(link) == "http://testserver:8781"
        # never "any site" (the owner, 2026-11-16): embedding needs at least one named site
        assert client.put(f"/api/artifacts/{aid}/link", json={"embed": True}).status_code == 400
        assert ancestors(link) == "http://testserver:8781"
        named = _ok(client.put(f"/api/artifacts/{aid}/link", json={"embed": True,
                                                                     "embed_origins": ["https://blog.example.org"]}))
        assert named["embed"] is True and named["embed_origins"] == ["https://blog.example.org"]
        assert ancestors(link) == "http://testserver:8781 https://blog.example.org"
        assert _get(pages, link).headers["content-security-policy"].startswith("sandbox allow-scripts")   # still opaque
        assert ancestors(_ok(client.get(f"/api/artifacts/{aid}"))["view_url"]) == "http://testserver:8781"
        assert client.put(f"/api/artifacts/{aid}/link", json={"embed_origins": ["javascript:x"]}).status_code == 400
        cleared = _ok(client.put(f"/api/artifacts/{aid}/link", json={"embed_origins": []}))     # the last site gone
        assert cleared["embed"] is False and ancestors(link) == "http://testserver:8781"
        _ok(client.put(f"/api/artifacts/{aid}/link", json={"embed": True, "embed_origins": ["https://a.example.org"]}))
        _ok(client.put(f"/api/artifacts/{aid}/link", json={"embed": False}))
        assert ancestors(link) == "http://testserver:8781"


def test_folders(isolated_settings):
    with _client() as client:
        made = _ok(client.post("/api/artifacts", json={**PAGE, "folder": "Clienti"}))
        other = _ok(client.post("/api/artifacts", json=PAGE))
        assert made["folder"] == "Clienti" and other["folder"] == ""
        assert _ok(client.get("/api/artifacts/folders")) == {"folders": [{"name": "Clienti", "count": 1}]}
        _ok(client.put(f"/api/artifacts/{other['id']}/folder", json={"folder": "  Clienti "}))
        rows = _ok(client.get("/api/artifacts", params={"folder": "Clienti", "scope": "everything"}))["artifacts"]
        assert {row["id"] for row in rows} == {made["id"], other["id"]} and rows[0]["folder"] == "Clienti"
        _ok(client.put(f"/api/artifacts/{made['id']}/folder", json={"folder": ""}))
        assert [r["id"] for r in _ok(client.get("/api/artifacts", params={"folder": ""}))["artifacts"]] == [made["id"]]
        assert _ok(client.put(f"/api/artifacts/{other['id']}", json={**TWO, "folder": "Archivio"}))["folder"] == "Archivio"


def test_save_a_copy(isolated_settings):
    with _client() as client:
        ada, maxi, eve, made, maxi_id = _setup(client)
        aid = made["id"]
        _ok(client.put(f"/api/artifacts/{aid}", json=TWO, headers=ada))
        assert client.post(f"/api/artifacts/{aid}/copy", json={}, headers=maxi).status_code == 404      # not his
        _ok(client.put(f"/api/artifacts/{aid}/members/{maxi_id}", json={"role": "viewer"}, headers=ada))
        copy = _ok(client.post(f"/api/artifacts/{aid}/copy", json={"title": "Copia di Plan"}, headers=maxi))
        assert copy["id"] != aid and copy["is_owner"] is True and copy["title"] == "Copia di Plan"
        assert copy["current_version"] == 1 and copy["visibility"] == "private"
        assert [(v["author"], v["label"], v["author_id"]) for v in copy["versions"]] == [("user", "Copia di Plan", maxi_id)]
        assert copy["capabilities"] == {"comments": True}
        assert _ok(client.get(f"/api/artifacts/{copy['id']}/source", headers=maxi))["content"] == "<h1>two</h1>"
        assert client.get(f"/api/artifacts/{copy['id']}", headers=ada).status_code == 404          # his own now
        # by the link's key, the version the owner fixed for the link
        link = _ok(client.post(f"/api/artifacts/{aid}/share", json={"visibility": "shared"}, headers=ada))["share_url"]
        _ok(client.put(f"/api/artifacts/{aid}/link", json={"shared_version": 1}, headers=ada))
        token = link.split("@")[1].strip("/")
        by_link = _ok(client.post(f"/api/artifacts/{aid}/copy", json={"key": token}, headers=eve))
        assert by_link["title"] == "Copy of Plan"
        assert _ok(client.get(f"/api/artifacts/{by_link['id']}/source", headers=eve))["content"] == "<h1>one</h1>"
        assert client.post(f"/api/artifacts/{aid}/copy", json={"key": "x" * 30}, headers=eve).status_code == 404
