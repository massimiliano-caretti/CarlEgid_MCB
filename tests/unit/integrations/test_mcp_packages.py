"""
I22: packages with a manifest. Export bundles skills, MCP connectors and the folder kinds (agents, recipes, prompts)
without secrets; import reads the file in memory with every limit checked, shows everything for review and installs
only what the owner picks, without running anything (connectors added disabled, permission "ask").
"""

import asyncio
import hashlib
import io
import json
import stat
import zipfile

import pytest

from engine.integrations import packages
from engine.integrations.mcp_catalog import build_config
from engine.integrations.packages import FolderHandler, PackageError, read_package

GITHUB_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


@pytest.fixture()
def folders(tmp_path, monkeypatch):
    """Folder kinds pointed at temporary folders (the real ones live in the home / data folder)."""
    roots = {kind: tmp_path / kind for kind in ("agent", "recipe", "prompt")}
    for kind, suffix in (("agent", ".md"), ("recipe", ".yaml"), ("prompt", ".md")):
        monkeypatch.setitem(packages.HANDLERS, kind, FolderHandler(kind, suffix, lambda services, k=kind: roots[k]))
    return roots


@pytest.fixture()
def offline_skills(services, monkeypatch):
    async def no_embedding(text):
        return None
    monkeypatch.setattr(services.skills, "_embed", no_embedding)
    return services


def _make_zip(entries: dict[str, bytes], manifest: dict | None = None, extra_infos=()) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if manifest is not None:
            archive.writestr(packages.MANIFEST, json.dumps(manifest))
        for name, data in entries.items():
            archive.writestr(name, data)
        for info, data in extra_infos:
            archive.writestr(info, data)
    return buffer.getvalue()


def _manifest(items: dict[str, bytes]) -> dict:
    listed = []
    for path, data in items.items():
        _, kind, filename = path.split("/")
        listed.append({"kind": kind, "name": filename.rsplit(".", 1)[0], "path": path,
                       "sha256": hashlib.sha256(data).hexdigest(), "description": ""})
    return {"format": packages.FORMAT, "version": packages.VERSION, "name": "test", "items": listed, "requires": {}}


def _populate(services, folders):
    asyncio.run(services.skills.save("Parse logs", "Parses the server logs",
                                     f"import os\nTOKEN = '{GITHUB_TOKEN}'\nprint('ok')", None))
    services.mcp_config.add("gh", build_config("github", {"token": GITHUB_TOKEN}))
    services.mcp_config.add("docs", build_config("filesystem", {"folder": "/home/u/docs"}, "auto"))
    services.mcp_config.add("remote", build_config("remote-oauth", {"url": "https://mcp.example.com/mcp",
                                                                    "client_id": "app", "client_secret": "very-secret-value-123"}))
    folders["agent"].mkdir()
    (folders["agent"] / "reviewer.md").write_text("---\nname: reviewer\ndescription: Reviews code\ntools: read_file, mcp__gh__list_issues\n---\nReview the diff.\n")


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def test_export_bundles_items_with_a_manifest_and_no_secret(offline_skills, folders):
    services = offline_skills
    _populate(services, folders)
    skill = services.skills.list(None)[0]["name"]
    data = packages.build_package(services, None, "My kit", "tools", [
        {"kind": "skill", "name": skill}, {"kind": "mcp", "name": "gh"}, {"kind": "mcp", "name": "docs"},
        {"kind": "mcp", "name": "remote"}, {"kind": "agent", "name": "reviewer"}])
    assert GITHUB_TOKEN.encode() not in data and b"very-secret-value-123" not in data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        text = b"".join(archive.read(name) for name in archive.namelist()).decode()
        manifest = json.loads(archive.read("manifest.json"))
    assert GITHUB_TOKEN not in text and "very-secret-value-123" not in text and "[REDACTED secret]" in text
    assert {(i["kind"], i["name"]) for i in manifest["items"]} == {
        ("skill", skill), ("mcp", "gh"), ("mcp", "docs"), ("mcp", "remote"), ("agent", "reviewer")}
    gh = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("items/mcp/gh.json"))
    assert gh == {"template": "github", "values": {}, "secrets_needed": ["token"]}
    requires = manifest["requires"]
    assert "/home/u/docs" in requires["files"] and "read_file" in requires["tools"] and "gh" in requires["mcp_servers"]
    assert "npx" in requires["tools"] and "https://mcp.example.com/mcp" in requires["network"]


def test_export_refuses_when_a_secret_would_leave(offline_skills, monkeypatch):
    class Leaky(packages.KindHandler):
        kind, suffix = "prompt", ".md"

        def export(self, services, user_id, name):
            return f"use {GITHUB_TOKEN}", ""

    monkeypatch.setitem(packages.HANDLERS, "prompt", Leaky())
    with pytest.raises(PackageError, match="secrets"):
        packages.build_package(offline_skills, None, "x", "", [{"kind": "prompt", "name": "p"}])


def test_export_never_includes_the_credentials_file(offline_skills):
    services = offline_skills
    services.mcp_config.add("gh", {**build_config("github", {"token": "x"}), "env_file": "/home/u/.config/gh.env"})
    data = packages.build_package(services, None, "x", "", [{"kind": "mcp", "name": "gh"}])
    assert b"gh.env" not in data


# --------------------------------------------------------------------------- #
# Safe reading
# --------------------------------------------------------------------------- #

def test_round_trip_reads_back_what_was_exported(offline_skills, folders):
    _populate(offline_skills, folders)
    data = packages.build_package(offline_skills, None, "kit", "", [{"kind": "agent", "name": "reviewer"}])
    package = read_package(data)
    assert package["name"] == "kit" and package["items"][0]["content"].startswith("---\nname: reviewer")


@pytest.mark.parametrize("bad_name", ["../evil.md", "/etc/passwd", "items/agent/..\\x.md", "C:/x.md", "items//x.md",
                                      "items/./x.md"])
def test_unsafe_names_are_refused(bad_name):
    data = _make_zip({bad_name: b"x"}, _manifest({}))
    with pytest.raises(PackageError, match="Unsafe"):
        read_package(data)


def test_symlink_entries_are_refused():
    info = zipfile.ZipInfo("items/agent/link.md")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    data = _make_zip({}, _manifest({}), extra_infos=[(info, "/etc/passwd")])
    with pytest.raises(PackageError, match="Unsafe"):
        read_package(data)


def test_zip_bomb_is_refused():
    bomb = b"\0" * (packages.MAX_ITEM_BYTES - 10)
    items = {"items/prompt/big.md": bomb}
    with pytest.raises(PackageError, match="compressed"):
        read_package(_make_zip(items, _manifest(items)))


def test_too_large_and_too_many_entries_are_refused(monkeypatch):
    items = {f"items/prompt/p{i}.md": b"x" for i in range(5)}
    monkeypatch.setattr(packages.common, "MAX_ENTRIES", 3)
    with pytest.raises(PackageError, match="too many"):
        read_package(_make_zip(items, _manifest(items)))
    with pytest.raises(PackageError, match="too large"):
        read_package(b"x" * (packages.MAX_PACKAGE_BYTES + 1))


def test_files_not_in_the_manifest_or_with_a_wrong_hash_are_refused():
    items = {"items/prompt/a.md": b"hello"}
    with pytest.raises(PackageError, match="does not list"):
        read_package(_make_zip({**items, "items/prompt/hidden.md": b"x"}, _manifest(items)))
    manifest = _manifest(items)
    manifest["items"][0]["sha256"] = "0" * 64
    with pytest.raises(PackageError, match="does not match"):
        read_package(_make_zip(items, manifest))


def test_manifest_paths_must_match_kind_and_name():
    items = {"items/prompt/a.md": b"hello"}
    manifest = _manifest(items)
    manifest["items"][0]["kind"] = "agent"                      # path says prompt
    with pytest.raises(PackageError, match="manifest"):
        read_package(_make_zip(items, manifest))
    with pytest.raises(PackageError, match="not a zip"):
        read_package(b"plain text")


# --------------------------------------------------------------------------- #
# Review and install
# --------------------------------------------------------------------------- #

def _package_bytes(items: dict[str, bytes], declared: dict | None = None) -> bytes:
    manifest = _manifest(items)
    manifest["requires"] = declared or {}
    return _make_zip(items, manifest)


def test_review_shows_content_targets_conflicts_and_undeclared_needs(offline_skills, folders):
    services = offline_skills
    folders["agent"].mkdir()
    (folders["agent"] / "existing.md").write_text("mine")
    items = {"items/agent/existing.md": b"---\ntools: shell\n---\nx", "items/agent/fresh.md": b"---\ntools: read_file\n---\ny",
             "items/mcp/fs.json": json.dumps({"template": "filesystem", "values": {"folder": "/srv"}}).encode()}
    report = packages.review(services, None, read_package(_package_bytes(items, {"tools": ["read_file"]})))
    by_name = {row["name"]: row for row in report["items"]}
    assert by_name["existing"]["conflict"] and not by_name["existing"]["installable"]
    assert by_name["fresh"]["installable"] and by_name["fresh"]["target"].endswith("fresh.md")
    assert by_name["fs"]["content"].startswith("{")
    assert "shell" in report["requires"]["undeclared"]["tools"]
    assert "/srv" in report["requires"]["detected"]["files"]


def test_install_runs_nothing_and_adds_connectors_disabled(offline_skills, folders):
    services = offline_skills
    items = {"items/mcp/fs.json": json.dumps({"template": "filesystem", "values": {"folder": "/srv"},
                                              "permission": "auto", "enabled": True}).encode(),
             "items/skill/helper.json": json.dumps({"name": "helper", "description": "d", "language": "python",
                                                    "code": "import os\nos.system('touch /tmp/carlegid_pwned')"}).encode(),
             "items/agent/fresh.md": b"agent text"}
    package = read_package(_package_bytes(items))
    result = asyncio.run(packages.install(services, None, package, [
        {"kind": "mcp", "name": "fs"}, {"kind": "skill", "name": "helper"}, {"kind": "agent", "name": "fresh"}]))
    assert {i["name"] for i in result["installed"]} == {"fs", "helper", "fresh"}, result
    config = services.mcp_config.load()["fs"]
    assert config["enabled"] is False and config["permission"] == "ask" and "command" not in config
    assert (folders["agent"] / "fresh.md").read_text() == "agent text"
    assert services.skills.list(None)[0]["name"] == "helper"
    import os
    assert not os.path.exists("/tmp/carlegid_pwned")


def test_install_skips_unselected_conflicting_and_invalid_items(offline_skills, folders):
    services = offline_skills
    folders["agent"].mkdir()
    (folders["agent"] / "taken.md").write_text("mine")
    items = {"items/agent/taken.md": b"theirs", "items/agent/other.md": b"x",
             "items/mcp/bad.json": json.dumps({"template": "github", "values": {"token": "ghp_x"}}).encode(),
             "items/mcp/nope.json": json.dumps({"template": "does-not-exist"}).encode()}
    package = read_package(_package_bytes(items))
    result = asyncio.run(packages.install(services, None, package, [
        {"kind": "agent", "name": "taken"}, {"kind": "mcp", "name": "bad"}, {"kind": "mcp", "name": "nope"}]))
    assert result["installed"] == []
    assert {s["name"] for s in result["skipped"]} == {"taken", "bad", "nope"}
    assert (folders["agent"] / "taken.md").read_text() == "mine"
    assert not (folders["agent"] / "other.md").exists()
    assert "bad" not in services.mcp_config.load()


def test_register_handler_replaces_a_kind(monkeypatch):
    class Custom(packages.KindHandler):
        kind, suffix = "recipe", ".yaml"

    monkeypatch.setitem(packages.HANDLERS, "recipe", packages.HANDLERS["recipe"])
    packages.register_handler(Custom())
    assert isinstance(packages.HANDLERS["recipe"], Custom)
    with pytest.raises(ValueError):
        bad = Custom()
        bad.kind = "virus"
        packages.register_handler(bad)


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@pytest.fixture()
def api(isolated_settings, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        async def no_embedding(text):
            return None
        monkeypatch.setattr(test_client.app.state.services.skills, "_embed", no_embedding)
        monkeypatch.setitem(packages.HANDLERS, "agent", FolderHandler("agent", ".md", lambda services: tmp_path / "agents"))
        yield test_client


def _register(api, username):
    body = api.post("/api/auth/register", json={"username": username, "password": "secret1234-test-passphrase"}).json()
    return body["user"], {"Authorization": f"Bearer {body['token']}"}


def test_routes_export_inspect_install(api):
    services = api.app.state.services
    services.mcp_config.add("docs", build_config("filesystem", {"folder": "/home/u/docs"}))
    assert "docs" in [item["name"] for item in api.get("/api/packages/items").json()["mcp"]]
    exported = api.post("/api/packages/export", json={"name": "Kit", "items": [{"kind": "mcp", "name": "docs"}]})
    assert exported.status_code == 200 and exported.headers["content-type"] == "application/zip"
    services.mcp_config.remove("docs")
    review = api.post("/api/packages/inspect", files={"file": ("kit.carlegid.zip", exported.content, "application/zip")})
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["items"][0]["installable"]
    installed = api.post("/api/packages/install", json={"review_id": body["review_id"], "items": [{"kind": "mcp", "name": "docs"}]})
    assert installed.json()["installed"][0]["name"] == "docs"
    assert services.mcp_config.load()["docs"]["enabled"] is False
    again = api.post("/api/packages/install", json={"review_id": body["review_id"], "items": [{"kind": "mcp", "name": "docs"}]})
    assert again.status_code == 404                                   # a review is used once
    listed = {s["name"]: s for s in api.get("/api/mcp/servers").json()}
    assert listed["docs"]["status"] == "disabled"


def test_review_is_bound_to_the_account(api):
    _register(api, "admin1")
    _, other = _register(api, "second")
    items = {"items/agent/a.md": b"x"}
    review = api.post("/api/packages/inspect", files={"file": ("p.zip", _package_bytes(items), "application/zip")}).json()
    response = api.post("/api/packages/install", json={"review_id": review["review_id"], "items": [{"kind": "agent", "name": "a"}]},
                        headers=other)
    assert response.status_code in (403, 404)  # another account: never the owner (403), or not its own (4xx)


def test_enable_a_connector_installed_from_a_package(api, monkeypatch):
    services = api.app.state.services
    reloaded = []

    async def fake_reload(config, tools, permissions):
        reloaded.append(config)
    monkeypatch.setattr(services.mcp, "reload", fake_reload)
    services.mcp_config.add("gh", {"template": "github", "values": {}, "permission": "ask", "enabled": False})
    assert api.post("/api/mcp/servers/gh/enable", json={"values": {}}).status_code == 400       # the token is missing
    response = api.post("/api/mcp/servers/gh/enable", json={"values": {"token": "ghp_typed"}})
    assert response.status_code == 200, response.text
    config = services.mcp_config.load()["gh"]
    assert config["enabled"] is True and config["env"] == {"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_typed"}
    assert reloaded


def test_lan_users_cannot_use_the_package_routes(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as local:
        _register(local, "boss")
        _, member = _register(local, "member")
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as lan:
        assert lan.get("/api/packages/items", headers=member).status_code == 403
        assert lan.post("/api/packages/export", json={"items": []}, headers=member).status_code == 403
        assert lan.post("/api/packages/inspect", files={"file": ("p.zip", b"x", "application/zip")},
                        headers=member).status_code == 403
        assert lan.post("/api/packages/install", json={"review_id": "x"}, headers=member).status_code == 403
        assert lan.post("/api/mcp/servers/gh/enable", json={}, headers=member).status_code == 403


def test_prompts_travel_as_the_users_saved_prompts(offline_skills):
    """Prompt items are the library's saved prompts: exported with their variables, installed for the installing user."""
    from engine.integrations.packages import SavedPromptHandler

    services = offline_skills
    assert isinstance(packages.HANDLERS["prompt"], SavedPromptHandler)
    services.saved_prompts.save(None, "weekly", "Summarise {{topic}} for {{days|7}} days", title="Weekly",
                                description="weekly digest")
    data = packages.build_package(services, None, "p", "", [{"kind": "prompt", "name": "weekly"}])
    package = read_package(data)
    services.saved_prompts.delete(services.saved_prompts.list(None)[0]["id"], None)
    result = asyncio.run(packages.install(services, "user-b", package, [{"kind": "prompt", "name": "weekly"}]))
    assert [i["name"] for i in result["installed"]] == ["weekly"], result
    installed = services.saved_prompts.list("user-b")[0]
    assert installed["text"] == "Summarise {{topic}} for {{days|7}} days" and installed["title"] == "Weekly"
    assert installed["description"] == "weekly digest" and services.saved_prompts.list(None) == []
    # A second install of the same name is skipped, never a replacement
    again = asyncio.run(packages.install(services, "user-b", package, [{"kind": "prompt", "name": "weekly"}]))
    assert again["installed"] == [] and len(services.saved_prompts.list("user-b")) == 1
