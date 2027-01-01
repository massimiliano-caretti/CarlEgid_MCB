"""
"Install this AppliCE as an app" (RG-11, engine/assistant/artifacts/install_app.py) through the real engine: off by
default (404 and no config flag); on, only on the artifacts origin; the install page, manifest and worker of one
AppliCE scoped to its own address; the worker's policy and file list name that AppliCE and the public libraries only;
the AppliCE's own page keeps its policy byte for byte; a share link keeps its sandbox and is told so; "_app" is a
reserved name for an AppliCE's files.
"""

from __future__ import annotations

import json
import re
import time

from engine.assistant.artifacts import install_app, serving
from tests.unit.api.test_artifact_routes import PAGE
from tests.unit.api.test_artifacts_origin import ORIGIN, _get, _origin_client
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _turn_on(client) -> None:
    client.app.state.services.settings.interface.applice_install = True


def _config(text: str) -> dict:
    return json.loads(re.search(r"const CONFIG = (\{.*?\});\n", text).group(1))


def test_off_by_default_nothing_answers(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        assert _ok(owner.get("/api/config"))["applice_install"] is False
        assert owner.get(f"/api/artifacts/{created['id']}/app").status_code == 404
        pages = _origin_client(owner.app)
        for name in ("", "sw.js", "manifest.webmanifest", "install.js", "icon-192.png"):
            assert _get(pages, created["view_url"] + "_app/" + name).status_code == 404, name


def test_the_owners_install_page_worker_and_manifest(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        pages = _origin_client(owner.app)
        before = _get(pages, created["view_url"]).headers["content-security-policy"]
        _turn_on(owner)
        assert _ok(owner.get("/api/config"))["applice_install"] is True
        app = _ok(owner.get(f"/api/artifacts/{created['id']}/app"))
        assert app["offline"] == "full" and app["url"].startswith(f"{ORIGIN}/a/{created['id']}/@")
        prefix = app["url"][len(ORIGIN):-len("_app/")]
        days = (time.mktime(time.strptime(app["expires_at"][:19], "%Y-%m-%dT%H:%M:%S")) - time.time()) / 86400
        assert install_app.APP_KEY_DAYS - 2 < days <= install_app.APP_KEY_DAYS + 1
        # the long key opens the page as the owner's own: no opaque sandbox, the policy exactly as before
        page = _get(pages, prefix)
        assert page.status_code == 200 and page.headers["content-security-policy"] == before.replace(
            created["view_url"], prefix)
        assert "worker-src 'none'" in before and "connect-src 'none'" in before

        shell = _get(pages, prefix + "_app/", headers={"Accept-Language": "it-IT,it;q=0.9"})
        policy = shell.headers["content-security-policy"]
        assert shell.status_code == 200 and not policy.startswith("sandbox")
        assert f"worker-src {ORIGIN}{prefix}_app/sw.js" in policy and f"manifest-src {ORIGIN}{prefix}_app/" in policy
        assert f"script-src {ORIGIN}{prefix}_app/install.js;" in policy and "'unsafe-inline'" not in policy.split(
            "style-src")[0] and "frame-ancestors 'none'" in policy and "connect-src 'none'" in policy
        assert re.findall(r"<script[^>]*>", shell.text) == ['<script src="install.js">']
        assert 'rel="manifest" href="manifest.webmanifest"' in shell.text and "Installa come app" in shell.text

        manifest = _get(pages, prefix + "_app/manifest.webmanifest").json()
        assert manifest["scope"] == manifest["start_url"] == manifest["id"] == prefix
        assert manifest["name"] == "Demo" and manifest["display"] == "standalone"

        worker = _get(pages, prefix + "_app/sw.js")
        assert worker.status_code == 200 and worker.headers["service-worker-allowed"] == prefix
        assert worker.headers["content-security-policy"] == \
            f"default-src 'none'; connect-src {ORIGIN}{prefix} {ORIGIN}{serving.SHARED_VENDOR}"
        config = _config(worker.text)
        assert config["prefix"] == prefix and config["files"][0] == prefix
        assert set(config["files"]) == {prefix, prefix + "index.html", prefix + "app.js"}
        assert prefix.split("@")[1].rstrip("/") not in config["cache"]          # the key never names the cache
        assert "{date}" in config["texts"]["offline"]
        assert _get(pages, prefix + "_app/icon-192.png").headers["content-type"] == "image/png"
        assert _get(pages, prefix + "_app/other.js").status_code == 404


def test_only_on_the_artifacts_origin(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        _turn_on(owner)
        fetched = _get(owner, created["view_url"] + "_app/sw.js", headers={"Sec-Fetch-Mode": "cors"})
        assert fetched.status_code == 404                               # never a worker at the engine's own address
        moved = _get(owner, created["view_url"] + "_app/", headers={"Sec-Fetch-Mode": "navigate"})
        assert moved.status_code == 307 and moved.headers["location"] == ORIGIN + created["view_url"] + "_app/"
        owner.app.state.services.settings.server.artifacts_port = 0
        assert owner.get(f"/api/artifacts/{created['id']}/app").status_code == 409
        assert _ok(owner.get("/api/config"))["applice_install"] is False


def test_a_share_link_keeps_its_sandbox_and_keeps_its_page_only(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        shared = _ok(owner.post(f"/api/artifacts/{created['id']}/share", json={"visibility": "shared"}))
        _turn_on(owner)
        lan = _origin_client(owner.app, client=("192.168.1.50", 50002))     # a device of the network, no account
        page = _get(lan, shared["share_url"])
        assert page.headers["content-security-policy"].startswith("sandbox allow-scripts")
        worker = _get(lan, shared["share_url"] + "_app/sw.js")
        assert _config(worker.text)["files"] == [shared["share_url"]]
        shell = _get(lan, shared["share_url"] + "_app/")
        assert shell.status_code == 200 and "keeps its sandbox" in shell.text and "shared with this link" in shell.text
        assert _get(lan, f"/a/{created['id']}/@wrong/_app/").status_code == 404
        _ok(owner.post(f"/api/artifacts/{created['id']}/share", json={"visibility": "private"}))
        assert _get(lan, shared["share_url"] + "_app/sw.js").status_code == 404      # stopped sharing: gone


def test_app_is_a_reserved_name_and_parsed_apart(isolated_settings):
    with _client() as owner:
        bad = owner.post("/api/artifacts", json={**PAGE, "files": PAGE["files"] + [{"path": "_app/sw.js", "content": "x"}]})
        assert bad.status_code == 400
    assert serving.parse_address("@k/_app/") == serving.PageAddress("k", None, "", None, "")
    assert serving.parse_address("@k/_app/sw.js").app == "sw.js"
    assert serving.parse_address("_app/sw.js") is None                   # never without a key
    assert serving.parse_address("@k/v/2/_app/sw.js") is None            # never for an old version
    assert serving.parse_address("@k/_app/a/b") is None
