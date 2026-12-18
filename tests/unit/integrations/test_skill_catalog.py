"""
SKC-1: the official skill catalogs (engine/integrations/skill_catalog.py) on a recorded GitHub answer
(tests/fixtures/skill_catalog/anthropics_skills.json), through a fake HTTP layer: no real network.

  - the tree gives the skill folders (the repository's root excluded, a folder with a symbolic link not installable),
    each SKILL.md's name, description and licence (a proprietary one shown as it is), the link to its page;
  - the cache: fresh for a day (no request), then revalidated with If-None-Match (a 304 reads nothing again); an
    unchanged SKILL.md is not read again; a refusal of the rate limit keeps the last catalog and says when to retry;
  - only https to api.github.com and raw.githubusercontent.com; a generic User-Agent, no token;
  - install: the files of one listed skill, checked against their git hashes, through the strict import (never over
    an existing skill, nothing run); the size the owner confirmed must match; the routes are the owner's.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations import skill_catalog as catalogs
from engine.memory.agent_skills import AgentSkillLibrary
from engine.memory.skill_editor import creator

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "skill_catalog" / "anthropics_skills.json")
                     .read_text(encoding="utf-8"))
API = "https://api.github.com/repos/anthropics/skills"
RAW = "https://raw.githubusercontent.com/anthropics/skills/main/"


class FakeGitHub:
    """GitHub's answers from the fixture; records every call; ETags honoured; can refuse like the rate limit."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.refuse = False
        self.files = dict(FIXTURE["files"])

    async def __call__(self, url, headers, cap):
        catalogs.check_url(url)
        self.calls.append((url, dict(headers)))
        if self.refuse:
            return 403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1900000000"}, b"{}"
        if url == API:
            body, etag = FIXTURE["repo"], '"repo-1"'
        elif url == f"{API}/git/trees/main?recursive=1":
            body, etag = FIXTURE["tree"], '"tree-1"'
        elif url.startswith(RAW) and url[len(RAW):] in self.files:
            return 200, {}, self.files[url[len(RAW):]].encode("utf-8")
        else:
            return 404, {}, b"Not Found"
        if headers.get("If-None-Match") == etag:
            return 304, {"etag": etag}, b""
        return 200, {"etag": etag}, json.dumps(body).encode("utf-8")


def settings(tmp_path, sources=None):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")),
                           agent=SimpleNamespace(skill_catalog_sources=sources if sources is not None
                                                 else ["anthropics/skills"], portable_skills=True,
                                                 forked_skills=False))


def run(coroutine):
    return asyncio.run(coroutine)


def test_the_catalog_lists_the_skill_folders_with_their_licence(tmp_path):
    github = FakeGitHub()
    found = run(catalogs.catalog(settings(tmp_path), github, now=1000.0))
    assert found["errors"] == [] and found["sources"] == ["anthropics/skills"] and found["checked_at"] == 1000.0
    by_path = {skill["path"]: skill for skill in found["skills"]}
    assert sorted(by_path) == ["skills/linked", "skills/pdf", "skills/skill-creator", "template"]
    pdf = by_path["skills/pdf"]
    assert pdf["name"] == "pdf" and pdf["license"] == "Proprietary. LICENSE.txt has complete terms"
    assert pdf["license_file"] == "LICENSE.txt" and pdf["installable"]
    assert pdf["url"] == "https://github.com/anthropics/skills/tree/main/skills/pdf"
    assert pdf["license_url"].endswith("/skills/pdf/LICENSE.txt")
    assert {f["path"] for f in pdf["files"]} == {"SKILL.md", "LICENSE.txt", "reference.md",
                                                 "scripts/check_fillable_fields.py"}
    assert pdf["total_bytes"] == sum(f["size"] for f in pdf["files"])
    assert not by_path["skills/linked"]["installable"]                     # a symbolic link inside
    assert by_path["template"]["name"] == "template-skill"
    for url, headers in github.calls:                                        # nothing personal, no token
        assert "Authorization" not in headers and url.startswith(("https://api.github.com/",
                                                                   "https://raw.githubusercontent.com/"))
    assert (tmp_path / "data" / "cache" / "skill_catalog" / "anthropics__skills.json").is_file()


def test_only_the_head_of_a_skill_md_is_asked_and_one_unreadable_skill_does_not_hide_the_others(tmp_path):
    """A long SKILL.md (115 KB in anthropics/skills) is read up to its frontmatter; a skill whose SKILL.md fails is
    listed by its folder name, and the other skills of the source are still there, without an error for the source."""
    github = FakeGitHub()
    real = github.__call__

    async def answer(url, headers, cap):
        if url.endswith("skills/pdf/SKILL.md"):
            github.calls.append((url, dict(headers)))
            raise catalogs.CatalogError(502, catalogs.msg("The catalog answer is too large: {url}", url=url))
        status, head, body = await real(url, headers, cap)
        if url.startswith(RAW) and status == 200:
            return 206, head, body                                         # GitHub's answer to a Range
        return status, head, body

    found = run(catalogs.catalog(settings(tmp_path), answer, now=1000.0))
    assert found["errors"] == []
    by_path = {skill["path"]: skill for skill in found["skills"]}
    assert sorted(by_path) == ["skills/linked", "skills/pdf", "skills/skill-creator", "template"]
    assert by_path["skills/pdf"]["name"] == "pdf" and by_path["skills/pdf"]["description"] == ""
    assert by_path["template"]["name"] == "template-skill"                  # a 206 is read like a 200
    raw_calls = [headers for url, headers in github.calls if url.startswith(RAW)]
    assert raw_calls and all(h.get("Range") == f"bytes=0-{catalogs.MAX_SKILL_FILE_BYTES - 1}" for h in raw_calls)


def test_a_rate_limit_on_a_skill_md_still_stops_the_source(tmp_path):
    github = FakeGitHub()
    real = github.__call__

    async def answer(url, headers, cap):
        if url.startswith(RAW):
            return 429, {"retry-after": "60"}, b""
        return await real(url, headers, cap)

    found = run(catalogs.catalog(settings(tmp_path), answer, now=1000.0))
    assert [error["source"] for error in found["errors"]] == ["anthropics/skills"] and found["skills"] == []


def test_the_cache_and_the_etags(tmp_path):
    github = FakeGitHub()
    config = settings(tmp_path)
    run(catalogs.catalog(config, github, now=1000.0))
    first = len(github.calls)
    run(catalogs.catalog(config, github, now=1000.0 + 3600))
    assert len(github.calls) == first                                        # fresh for a day: no request at all
    run(catalogs.catalog(config, github, now=1000.0 + catalogs.CACHE_TTL_S + 1))
    later = github.calls[first:]
    assert [url for url, _ in later] == [API, f"{API}/git/trees/main?recursive=1"]   # 304s: no SKILL.md read again
    assert later[0][1]["If-None-Match"] == '"repo-1"' and later[1][1]["If-None-Match"] == '"tree-1"'
    refreshed = run(catalogs.catalog(config, github, refresh=True, now=5000.0))
    assert len(refreshed["skills"]) == 4 and refreshed["checked_at"] == 5000.0


def test_a_rate_limit_keeps_the_last_catalog_and_says_when_to_retry(tmp_path):
    github = FakeGitHub()
    config = settings(tmp_path)
    run(catalogs.catalog(config, github, now=1000.0))
    github.refuse = True
    found = run(catalogs.catalog(config, github, refresh=True, now=2000.0))
    assert len(found["skills"]) == 4 and found["errors"][0]["retry_at"] == 1900000000.0
    assert found["errors"][0]["key"] == "GitHub's limit for requests without an account is reached: try again later"
    empty = run(catalogs.catalog(settings(tmp_path / "other"), github, now=1.0))
    assert empty["skills"] == [] and empty["errors"]


def test_only_the_two_github_hosts_and_valid_sources(tmp_path):
    for bad in ("http://api.github.com/x", "https://example.com/x", "https://api.github.com:8443/x",
                "https://user@raw.githubusercontent.com/x", "https://api.github.com.evil.io/x"):
        with pytest.raises(ValueError):
            catalogs.check_url(bad)
    assert catalogs.sources(settings(tmp_path, ["anthropics/skills", "bad source", "../x", "a/b/c", "o/r"])) == \
        ["anthropics/skills", "o/r"]
    assert catalogs.sources(SimpleNamespace(agent=SimpleNamespace())) == ["anthropics/skills"]


def test_install_goes_through_the_strict_import(tmp_path):
    github = FakeGitHub()
    config = settings(tmp_path)
    home = tmp_path / "home"
    services = SimpleNamespace(settings=config, agent_skill_library=AgentSkillLibrary(home=lambda: home,
                                                                                      plugins=lambda: []))
    run(catalogs.catalog(config, github, now=1000.0))
    package = run(catalogs.download(config, "anthropics/skills", "skills/pdf", github))
    assert package.folder == "pdf" and set(package.files) == {"SKILL.md", "LICENSE.txt", "reference.md",
                                                              "scripts/check_fillable_fields.py"}
    found = creator.bring_in(services, package, location="home_agents", name="", dry_run=False, project_root=None,
                             home=home)
    target = home / ".agents" / "skills" / "pdf"
    assert found["imported"] and (target / "scripts" / "check_fillable_fields.py").read_text() == \
        FIXTURE["files"]["skills/pdf/scripts/check_fillable_fields.py"]
    assert found["license"] == "Proprietary. LICENSE.txt has complete terms"
    with pytest.raises(Exception) as again:                                  # never over an existing skill
        creator.bring_in(services, package, location="home_agents", name="", dry_run=False, project_root=None,
                         home=home)
    assert getattr(again.value, "status", None) == 409
    # a file changed on GitHub since the catalog was loaded: refused, nothing written
    github.files["skills/skill-creator/references/schemas.md"] = "# Changed\n"
    with pytest.raises(catalogs.CatalogError) as changed:
        run(catalogs.download(config, "anthropics/skills", "skills/skill-creator", github))
    assert changed.value.status == 409
    with pytest.raises(catalogs.CatalogError) as unlisted:
        run(catalogs.download(config, "someone/else", "skills/pdf", github))
    assert unlisted.value.status == 404
    with pytest.raises(catalogs.CatalogError):
        run(catalogs.download(config, "anthropics/skills", "skills/linked", github))
    # the template's name (template-skill) differs from its folder (template): it goes in a folder named as the skill,
    # its files unchanged, so the standard's "name equals folder" holds without a rename by hand
    template = run(catalogs.download(config, "anthropics/skills", "template", github))
    checked = creator.bring_in(services, template, location="home_agents", name="", dry_run=True, project_root=None,
                               home=home)
    assert not checked["errors"] and checked["name"] == "template-skill"
    installed = creator.bring_in(services, template, location="home_agents", name="", dry_run=False, project_root=None,
                                 home=home)
    written = home / ".agents" / "skills" / "template-skill" / "SKILL.md"
    assert installed["imported"] and written.read_bytes() == template.files["SKILL.md"]
    assert not (home / ".agents" / "skills" / "template").exists()


def test_the_routes_are_the_owners_and_check_the_confirmed_size(isolated_settings, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    github = FakeGitHub()
    monkeypatch.setattr(catalogs, "http_fetch", github)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "lan", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        app.state.services.agent_skill_library = AgentSkillLibrary(home=lambda: home, plugins=lambda: [])
        lan = {"Authorization": f"Bearer {token}"}
        assert network.get("/api/skill-catalog", headers=lan).status_code == 403
        assert network.post("/api/skill-catalog/install", headers=lan, json={
            "source": "anthropics/skills", "path": "skills/pdf", "confirm_bytes": 1}).status_code == 403
        assert github.calls == []                                            # nothing fetched for a refused call
        found = local.get("/api/skill-catalog").json()
        pdf = next(skill for skill in found["skills"] if skill["path"] == "skills/pdf")
        body = {"source": "anthropics/skills", "path": "skills/pdf", "confirm_bytes": pdf["total_bytes"] + 1}
        assert local.post("/api/skill-catalog/install", json=body).status_code == 409
        installed = local.post("/api/skill-catalog/install", json={**body, "confirm_bytes": pdf["total_bytes"]})
        assert installed.status_code == 200, installed.text
        assert installed.json()["path"] == str(home / ".agents" / "skills" / "pdf" / "SKILL.md")
        assert local.post("/api/skill-catalog/install", json={**body, "confirm_bytes": pdf["total_bytes"]}
                          ).status_code == 409                               # already there
