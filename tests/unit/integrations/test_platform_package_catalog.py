"""
Package catalog from git repositories: the clone runs nothing of the repository (hooks, filters, submodules, other
protocols off), only https URLs, a size limit, packages listed from catalog.json and *.carlegid.zip and read in memory
with every check of the package import (a broken one is listed with its reason), downloading only after the owner's
explicit confirmation, review + install through the existing package flow, owner-only routes bound to the account.
No network: the clone is replaced by a function that writes the repository's files.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

import pytest

from engine.integrations import package_catalog, packages
from engine.integrations.packages import FolderHandler

AGENT = b"---\nname: reviewer\ndescription: Reviews code\n---\nReview the diff.\n"


def _package(items: dict[str, bytes], name: str = "kit") -> bytes:
    listed = []
    for path, data in items.items():
        _, kind, filename = path.split("/")
        listed.append({"kind": kind, "name": filename.rsplit(".", 1)[0], "path": path,
                       "sha256": hashlib.sha256(data).hexdigest(), "description": ""})
    manifest = {"format": packages.FORMAT, "version": packages.VERSION, "name": name, "description": "A kit",
                "items": listed, "requires": {}}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(packages.MANIFEST, json.dumps(manifest))
        for path, data in items.items():
            archive.writestr(path, data)
    return buffer.getvalue()


def _repository(files: dict[str, bytes]):
    """A cloner that 'downloads' these files."""
    calls = []

    def clone(url: str, target: Path, timeout_s: float, max_bytes: float = 0) -> None:
        calls.append(url)
        for relative, data in files.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    clone.calls = calls
    return clone


REPO = {
    "catalog.json": json.dumps({"packages": [
        {"path": "kits/review.carlegid.zip", "name": "Review kit", "description": "Code review agent"},
        {"path": "../outside.carlegid.zip", "name": "escape"}]}).encode(),
    "kits/review.carlegid.zip": _package({"items/agent/reviewer.md": AGENT}),
    "other/broken.carlegid.zip": b"not a zip",
    "README.md": b"hello",
}


def test_only_https_urls(isolated_settings):
    for url in ("http://example.com/x.git", "file:///etc", "ssh://git@example.com/x", "https://user:pw@example.com/x"):
        with pytest.raises(package_catalog.CatalogError):
            package_catalog.check_url(url)
    assert package_catalog.check_url(" https://example.com/x.git ") == "https://example.com/x.git"


def test_listing_reads_every_package_in_memory(isolated_settings):
    listing = package_catalog.browse(isolated_settings, "https://example.com/kits.git", cloner=_repository(REPO))
    rows = {row["path"]: row for row in listing["packages"]}
    assert set(rows) == {"kits/review.carlegid.zip", "other/broken.carlegid.zip", "../outside.carlegid.zip"}
    good = rows["kits/review.carlegid.zip"]
    assert good["name"] == "Review kit" and good["items"] == [{"kind": "agent", "name": "reviewer"}] and not good["error"]
    assert rows["other/broken.carlegid.zip"]["error"] and rows["other/broken.carlegid.zip"]["package"] is None
    assert rows["../outside.carlegid.zip"]["error"]                       # never read outside the clone
    public = package_catalog.public(listing)
    assert all("package" not in row for row in public["packages"])


def test_repository_size_limit(isolated_settings):
    isolated_settings.integrations["package_catalog"] = {"max_repo_mb": 0.001}
    with pytest.raises(package_catalog.CatalogError):
        package_catalog.browse(isolated_settings, "https://example.com/big.git",
                               cloner=_repository({"big.bin": b"x" * 5000}))


def test_git_clone_runs_nothing_of_the_repository(monkeypatch, tmp_path):
    seen = {}

    class Done:
        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def fake_popen(command, env, **kwargs):
        seen.update(command=command, env=env, kwargs=kwargs)
        return Done()
    monkeypatch.setattr(package_catalog.subprocess, "Popen", fake_popen)
    package_catalog.git_clone("https://example.com/x.git", tmp_path / "repo", 5)
    command, env = seen["command"], seen["env"]
    joined = " ".join(command)
    for setting in ("core.hooksPath=/dev/null", "protocol.allow=never", "protocol.https.allow=always",
                    "filter.lfs.smudge=", "core.symlinks=false", "submodule.recurse=false"):
        assert setting in joined
    assert "--no-recurse-submodules" in command and "--depth" in command
    assert command[command.index("--") + 1] == "https://example.com/x.git"         # never read as an option
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_ALLOW_PROTOCOL"] == "https"
    assert seen["kwargs"]["stdin"] is package_catalog.subprocess.DEVNULL


def test_a_clone_growing_past_the_limit_is_stopped_while_it_downloads(monkeypatch, tmp_path):
    """The size was checked only after the whole clone (review 2026-10-29)."""
    import sys

    target = tmp_path / "repo"
    writer = (f"import pathlib, time; p = pathlib.Path({str(target)!r}); p.mkdir(); "
              "(p / 'pack').write_bytes(b'x' * 5000); time.sleep(30)")
    real_popen = package_catalog.subprocess.Popen
    monkeypatch.setattr(package_catalog.subprocess, "Popen",
                        lambda command, **kwargs: real_popen([sys.executable, "-c", writer], **kwargs))
    monkeypatch.setattr(package_catalog, "SIZE_PROBE_S", 0.05)
    started = time.monotonic()
    with pytest.raises(package_catalog.CatalogError) as refused:
        package_catalog.git_clone("https://example.com/x.git", target, 20, max_bytes=1000)
    assert "larger" in str(refused.value) and time.monotonic() - started < 15


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    monkeypatch.setattr(package_catalog, "git_clone", _repository(REPO))
    monkeypatch.setitem(packages.HANDLERS, "agent", FolderHandler("agent", ".md", lambda services: tmp_path / "agents"))
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        test_client.agents_dir = tmp_path / "agents"
        yield test_client


def _register(api, username):
    body = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_browse_needs_confirmation_then_review_and_install(api):
    url = "https://example.com/kits.git"
    refused = api.post("/api/packages/catalog/browse", json={"url": url})
    assert refused.status_code == 409 and not package_catalog.git_clone.calls          # nothing downloaded
    listing = api.post("/api/packages/catalog/browse", json={"url": url, "confirmed": True})
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert package_catalog.git_clone.calls == [url]
    review = api.post("/api/packages/catalog/review", json={"browse_id": body["browse_id"],
                                                            "path": "kits/review.carlegid.zip"})
    assert review.status_code == 200, review.text
    assert review.json()["items"][0]["installable"]
    assert not (api.agents_dir / "reviewer.md").exists()                              # reviewing installs nothing
    installed = api.post("/api/packages/install", json={"review_id": review.json()["review_id"],
                                                        "items": [{"kind": "agent", "name": "reviewer"}]})
    assert installed.status_code == 200 and installed.json()["installed"][0]["name"] == "reviewer"
    assert (api.agents_dir / "reviewer.md").read_bytes() == AGENT
    broken = api.post("/api/packages/catalog/review", json={"browse_id": body["browse_id"],
                                                            "path": "other/broken.carlegid.zip"})
    assert broken.status_code == 404
    assert api.post("/api/packages/catalog/browse", json={"url": "http://example.com/x", "confirmed": True}).status_code == 400


def test_sources_and_account_binding(api):
    api.app.state.services.settings.integrations["package_catalog"] = {"sources": ["https://example.com/kits.git"]}
    _, boss = _register(api, "boss")
    _, member = _register(api, "member")
    assert api.get("/api/packages/catalog/sources", headers=boss).json()["sources"] == ["https://example.com/kits.git"]
    body = api.post("/api/packages/catalog/browse", headers=boss,
                    json={"url": "https://example.com/kits.git", "confirmed": True}).json()
    other = api.post("/api/packages/catalog/review", headers=member,
                     json={"browse_id": body["browse_id"], "path": "kits/review.carlegid.zip"})
    assert other.status_code in (403, 404)              # a browse belongs to the account that made it (403: never the owner)


def test_lan_users_cannot_use_the_catalog(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        _register(local, "boss")
        _, member = _register(local, "member")
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        assert lan.get("/api/packages/catalog/sources", headers=member).status_code == 403
        assert lan.post("/api/packages/catalog/browse", headers=member,
                        json={"url": "https://example.com/x.git", "confirmed": True}).status_code == 403
        assert lan.post("/api/packages/catalog/review", headers=member,
                        json={"browse_id": "x", "path": "y"}).status_code == 403
