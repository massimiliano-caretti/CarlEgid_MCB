"""
fetch_3d_asset (engine/tools/media/assets3d.py, engine/integrations/assets3d/fetch.py) on the catalogues played
offline:
  - never without the person's OK: the dialog is always asked (full access too) and shows licence, author, size and
    source; refused, nothing is downloaded; over the size cap, refused before asking; restricted, non-interactive or
    an unknown id, refused before anything;
  - the files are checked: sizes and published MD5s, the bytes of each kind (an executable named .jpg is refused),
    a glTF that points outside its own files is refused, an archive with a path out of its folder, a link or a bomb
    is refused; nothing is kept from a refused download;
  - a good download lands in the 3D library under data, indexed with licence, author, fidelity, clips and hashes;
    CC0 needs no credit (provenance kept), CC BY is credited;
  - Sketchfab needs the owner's own token, sent only to api.sketchfab.com.
"""

from __future__ import annotations

import asyncio
import io
import json
import stat
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from engine.formats.scene3d.assets_user import library_dir, load_library
from engine.integrations.assets3d import client, fetch
from engine.tools.framework.base import ToolContext
from engine.tools.media.assets3d import FetchAssetTool, FindAssetTool
from tests.unit.integrations.assets3d.fakes import SKETCHFAB_UID, Catalogues


@pytest.fixture
def network(monkeypatch, public_dns):
    fake = Catalogues()
    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(fake))
    client.reset()
    yield fake
    client.reset()


@pytest.fixture
def asked(services, monkeypatch):
    """The permission dialog: records each question, answers with `asked.answer`."""
    calls = SimpleNamespace(questions=[], answer=True)

    async def request(conversation_id, tool_name, arguments, summary, emit, **options):
        calls.questions.append({"tool": tool_name, "arguments": arguments, "summary": summary, **options})
        return calls.answer

    monkeypatch.setattr(services.permissions, "request", request)
    return calls


def _context(services, interactive: bool = True, restricted: bool = False) -> ToolContext:
    async def emit(event):
        return None

    return ToolContext(conversation_id="assets3d", model_name="m", services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _find(services, query: str = "chair", **arguments):
    return asyncio.run(FindAssetTool().run({"query": query, **arguments}, _context(services)))


def _fetch(services, asset_id: str, **options):
    return asyncio.run(FetchAssetTool().run({"id": asset_id}, _context(services, **options)))


def _library(services):
    return library_dir(services.settings)


def test_a_cc0_model_after_the_ok_lands_in_the_library(services, network, asked):
    network.serve_polyhaven_model()
    found = _find(services)
    assert found.ok and found.enable_tools == ["fetch_3d_asset"] and "polyhaven:ArmChair_01" in found.output
    result = _fetch(services, "polyhaven:ArmChair_01")
    assert result.ok, result.output
    [question] = asked.questions
    assert question["always_ask"] and question["force_ask"] and question["tool"] == "fetch_3d_asset"
    for shown in ("Arm Chair", "Author P0", "CC0", "polyhaven.com/a/ArmChair_01", "KB"):
        assert shown in question["summary"]
    folder = _library(services)
    entry = load_library(folder).assets["polyhaven_ArmChair_01"]
    assert entry["licence"] == "CC0 1.0 Universal" and entry["attribution"] is False and entry["fidelity"] == "realistic"
    assert entry["item"] == "chair" and entry["author"] == "Author P0" and entry["query"] == "chair"
    gltf = folder / entry["files"]["gltf"]
    assert gltf.is_file() and (gltf.parent / "textures" / "diff.jpg").is_file()
    assert set(entry["sha256"]) == {"polyhaven/ArmChair_01/ArmChair_01_1k.gltf", "polyhaven/ArmChair_01/ArmChair_01.bin",
                                    "polyhaven/ArmChair_01/textures/diff.jpg"}
    assert "Provenance (CC0, no credit needed)" in result.output and not result.structured["attribution"]
    assert not (folder / ".incoming").exists() or not any((folder / ".incoming").iterdir())
    again = _fetch(services, "polyhaven:ArmChair_01")
    assert again.structured["already"] and len(asked.questions) == 1      # already there: no second dialog


def test_refused_in_the_dialog_downloads_nothing(services, network, asked):
    network.serve_polyhaven_model()
    _find(services)
    asked.answer = False
    result = _fetch(services, "polyhaven:ArmChair_01")
    assert not result.ok and "did not allow" in result.output
    assert not any(r.url.host == "dl.polyhaven.org" for r in network.requests)
    assert load_library(_library(services)) is None or not load_library(_library(services)).assets


def test_over_the_size_cap_refused_before_asking(services, network, asked):
    network.serve_polyhaven_model()
    _find(services)
    services.settings.assets3d.max_download_mb = 0.0001                   # about 100 bytes
    result = _fetch(services, "polyhaven:ArmChair_01")
    assert not result.ok and "more than the limit" in result.output and asked.questions == []


@pytest.mark.parametrize(("options", "words"), [
    ({"restricted": True}, "Only the owner"),
    ({"interactive": False}, "nobody can answer"),
])
def test_refused_before_anything_without_an_owner_to_ask(services, network, asked, options, words):
    network.serve_polyhaven_model()
    _find(services)
    result = _fetch(services, "polyhaven:ArmChair_01", **options)
    assert not result.ok and words in result.output and asked.questions == []


def test_an_unknown_id_is_refused(services, network, asked):
    result = _fetch(services, "polyhaven:NeverShown")
    assert not result.ok and "run find_3d_asset first" in result.output and asked.questions == []


@pytest.mark.parametrize(("tamper", "words"), [
    ("md5", "MD5 is not the one published"),
    ("elf", "an executable"),
    ("outside", "outside its own files"),
])
def test_a_bad_file_is_refused_and_nothing_is_kept(services, network, asked, tamper, words):
    network.serve_polyhaven_model(tamper=tamper)
    _find(services)
    result = _fetch(services, "polyhaven:ArmChair_01")
    assert not result.ok and words in result.output and "Nothing was kept" in result.output
    folder = _library(services)
    assert not (folder / "polyhaven").exists()
    assert not (folder / ".incoming").exists() or not any((folder / ".incoming").iterdir())


def test_sketchfab_needs_the_owners_token(services, network, asked, monkeypatch):
    services.settings.assets3d.sketchfab = True
    monkeypatch.delenv("CARLEGID_SKETCHFAB_TOKEN", raising=False)
    _find(services, "horse", animated=True, realistic=True)
    result = _fetch(services, f"sketchfab:{SKETCHFAB_UID}")
    assert not result.ok and "CARLEGID_SKETCHFAB_TOKEN" in result.output and asked.questions == []


def test_sketchfab_with_the_token_is_credited(services, network, asked, monkeypatch):
    services.settings.assets3d.sketchfab = True
    monkeypatch.setenv("CARLEGID_SKETCHFAB_TOKEN", "secret-token")
    _find(services, "horse", animated=True, realistic=True)
    result = _fetch(services, f"sketchfab:{SKETCHFAB_UID}")
    assert result.ok, result.output
    assert "CC BY 4.0" in asked.questions[0]["summary"] and "Author B" in asked.questions[0]["summary"]
    assert result.structured["attribution"] and "Credit (shown automatically" in result.output
    assert result.structured["animations"] == ["Horse_Idle", "Horse_Walk", "Horse_Gallop"]
    entry = load_library(_library(services)).assets[f"sketchfab_{SKETCHFAB_UID}"]
    assert entry["item"] == "horse" and entry["fidelity"] == "realistic"
    assert entry["clip_roles"] == {"idle": "Horse_Idle", "walk": "Horse_Walk", "run": "Horse_Gallop"}
    for request in network.requests:
        has_token = "authorization" in request.headers
        assert has_token == (request.url.host == "api.sketchfab.com" and request.url.path.endswith("/download"))


def test_sketchfab_off_refuses(services, network, asked, monkeypatch):
    services.settings.assets3d.sketchfab = True
    _find(services, "horse")
    services.settings.assets3d.sketchfab = False
    result = _fetch(services, f"sketchfab:{SKETCHFAB_UID}")
    assert not result.ok and "Sketchfab is off" in result.output


def _zip(members: dict, link: str = "") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(info, "/etc/passwd")
    return buffer.getvalue()


ROLES = {"_Color": "diffuse", "_NormalGL": "normal"}


def test_unzip_keeps_only_the_maps(tmp_path):
    archive = tmp_path / "a.zip"
    archive.write_bytes(_zip({"Wood_1K-JPG_Color.jpg": b"\xff\xd8\xff\xe0" + b"\0" * 60,
                              "Wood_1K-JPG_NormalGL.jpg": b"\xff\xd8\xff\xe0" + b"\0" * 60,
                              "Wood.mtlx": b"<materialx/>", "run.sh": b"#!/bin/sh\n"}))
    out = tmp_path / "out"
    out.mkdir()
    assert fetch.unzip(archive, out, ROLES, 10 ** 6) == {"diffuse": "Wood_1K-JPG_Color.jpg",
                                                         "normal": "Wood_1K-JPG_NormalGL.jpg"}
    assert sorted(p.name for p in out.iterdir()) == ["Wood_1K-JPG_Color.jpg", "Wood_1K-JPG_NormalGL.jpg"]


@pytest.mark.parametrize(("members", "link", "words"), [
    ({"../evil_Color.jpg": b"\xff\xd8\xff\xe0"}, "", "unsafe member name"),
    ({"/abs/evil_Color.jpg": b"\xff\xd8\xff\xe0"}, "", "unsafe member name"),
    ({"a_Color.jpg": b"\xff\xd8\xff\xe0"}, "b_NormalGL.jpg", "a link inside"),
    ({"bomb_Color.jpg": b"\xff\xd8\xff\xe0" + b"\0" * 5_000_000}, "", "unpacks to too much"),
    ({"x_Color.jpg": b"\x7fELF" + b"\0" * 60}, "", "an executable"),
])
def test_unzip_refuses_traversal_links_bombs_and_executables(tmp_path, members, link, words):
    archive = tmp_path / "a.zip"
    archive.write_bytes(_zip(members, link))
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(fetch.Refused, match=words):
        fetch.unzip(archive, out, ROLES, 10 ** 8)
    assert not any(p.is_symlink() for p in out.rglob("*"))


def test_a_gltf_with_a_web_address_is_refused(tmp_path):
    from tests.unit.integrations.assets3d.fakes import gltf_json

    (tmp_path / "m.gltf").write_bytes(gltf_json("https://tracker.example/model.bin", ""))
    with pytest.raises(fetch.Refused, match="outside its own files"):
        fetch.check_gltf(tmp_path / "m.gltf", tmp_path)
    (tmp_path / "n.gltf").write_text(json.dumps({"asset": {"version": "1.0"}}))
    with pytest.raises(fetch.Refused, match="not glTF 2"):
        fetch.gltf_json(tmp_path / "n.gltf")
