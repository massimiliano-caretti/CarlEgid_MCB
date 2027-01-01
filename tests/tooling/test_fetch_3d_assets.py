"""
The one-time CC0 3D asset download (scripts/install/fetch_3d_assets.py, docs/SCENE3D_ACTORS.md), offline: a small
fake archive and a fake pin stand in for the real pack.
  - the real pins are consistent: CC0 Quaternius packs only, each from the author's itch.io store page, under 1 GB
    in all, each in its own folder under quaternius/, every target a safe relative path, every .gltf's .bin
    pinned beside it, the GLB pin equal to the one the Blender kit checks
    (motion_cycles.LIBRARY_GLB_SHA256);
  - an archive whose size or SHA-256 differs from the pin is refused and nothing is installed;
  - only the pinned members are copied out, each checked; a missing member, a symlink member, a member that differs
    from its pin, an unsafe target path refuse the whole install; the download folder is always removed;
  - a second run finds the pack in place and does nothing; a damaged installed file makes it install again;
  - download addresses are accepted only over https from itch.io's own hosts.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "install" / "fetch_3d_assets.py"
MEMBERS = {"Pack/Model.glb": b"glb bytes " * 50, "Pack/License.txt": b"CC0 1.0 Universal", "Pack/extra.exe": b"MZ"}


def _module():
    spec = importlib.util.spec_from_file_location("fetch_3d_assets_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _zip(path: Path, members: dict[str, bytes], link: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFREG | 0o644) << 16 if name.endswith(".glb") else 0   # both kinds occur
            zf.writestr(info, data)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return path


def _pack(archive: Path, members=MEMBERS, to=None) -> dict:
    data = archive.read_bytes()
    files = {name: {"to": (to or {}).get(name, name.split("/", 1)[1]), "size": len(members[name]),
                    "sha256": hashlib.sha256(members[name]).hexdigest()}
             for name in ("Pack/Model.glb", "Pack/License.txt")}
    return {"title": "Test pack", "page": "https://example.invalid/page", "store": "https://someone.itch.io/pack",
            "upload_id": 1, "upload_name": "pack.zip", "licence": "CC0 1.0", "licence_url": "https://x.invalid",
            "licence_evidence": ["test"], "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            "target": "maker/pack", "files": files}


def test_real_pins_are_cc0_quaternius_packs_matching_the_kit():
    fetch = _module()
    packs = fetch.load_packs()
    assert list(packs)[0] == "quaternius_ual1" and len(packs) == 8
    assert sum(pack["size"] for pack in packs.values()) < 1_000_000_000
    targets = [pack["target"] for pack in packs.values()]
    assert len(set(targets)) == len(targets) and all(t.startswith("quaternius/") for t in targets)
    for name, pack in packs.items():
        assert name.startswith("quaternius_") and pack["licence"].startswith("CC0"), name
        assert pack["store"].startswith("https://quaternius.itch.io/") and pack["page"].startswith(
            "https://quaternius.com/packs/"), name
        assert "CC0" in pack["licence_evidence"] and pack["tags"], name
        assert len(pack["sha256"]) == 64 and 100_000 < pack["size"] < fetch.MAX_ARCHIVE, name
        tos = [pin["to"] for pin in pack["files"].values()]
        assert len(set(tos)) == len(tos) and all(fetch.safe_name(to) for to in tos), name
        assert all(len(pin["sha256"]) == 64 and pin["size"] > 0 for pin in pack["files"].values()), name
        assert any(to.endswith((".glb", ".gltf", ".fbx")) for to in tos), name
        for to in tos:                                      # a .gltf needs its .bin beside it
            if to.endswith(".gltf"):
                assert to[:-5] + ".bin" in tos, to
    pack = packs["quaternius_ual1"]
    from engine.formats.scene3d.blender_side.kits import motion_cycles
    glb = [pin for pin in pack["files"].values() if pin["to"] == motion_cycles.LIBRARY_GLB.replace("\\", "/")]
    assert glb and glb[0]["sha256"] == motion_cycles.LIBRARY_GLB_SHA256
    assert pack["target"] == motion_cycles.LIBRARY_DIR.replace("\\", "/")


def test_install_from_file_copies_only_pinned_members(tmp_path):
    fetch = _module()
    archive = _zip(tmp_path / "in.zip", MEMBERS)
    pack = _pack(archive)
    base = tmp_path / "assets"
    folder = fetch.install("test", pack, base, archive, log=lambda *_: None)
    assert sorted(p.name for p in folder.iterdir()) == ["License.txt", "Model.glb", "manifest.json"]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["licence"] == "CC0 1.0" and manifest["sha256"] == pack["sha256"]
    assert not list((base / "maker").glob(".download-*"))
    lines = []
    fetch.install("test", pack, base, archive, log=lines.append)
    assert "already installed" in lines[0]
    (folder / "Model.glb").write_bytes(b"changed")
    assert not fetch.installed(pack, base)
    fetch.install("test", pack, base, archive, log=lambda *_: None)
    assert fetch.installed(pack, base)


@pytest.mark.parametrize("case", ["archive_hash", "archive_size", "member_hash", "missing", "symlink", "unsafe"])
def test_refusals_install_nothing(tmp_path, case):
    fetch = _module()
    members = {k: v for k, v in MEMBERS.items() if case != "symlink" or k != "Pack/Model.glb"}
    archive = _zip(tmp_path / "in.zip", members, link="Pack/Model.glb" if case == "symlink" else None)
    pack = _pack(archive, MEMBERS, to={"Pack/Model.glb": "../escape.glb"} if case == "unsafe" else None)
    if case == "archive_hash":
        pack["sha256"] = "0" * 64
    elif case == "archive_size":
        pack["size"] += 1
    elif case == "member_hash":
        pack["files"]["Pack/Model.glb"]["sha256"] = "1" * 64
    elif case == "missing":
        pack["files"]["Pack/Other.glb"] = {"to": "Other.glb", "size": 1, "sha256": "2" * 64}
    base = tmp_path / "assets"
    with pytest.raises(fetch.FetchError):
        fetch.install("test", pack, base, archive, log=lambda *_: None)
    assert not (base / "maker" / "pack").exists()
    assert not (tmp_path / "escape.glb").exists() and not (base / "maker" / "escape.glb").exists()
    assert not list((base / "maker").glob(".download-*"))


@pytest.mark.parametrize("name, ok", [("a/b.glb", True), ("b.glb", True), ("/etc/x", False), ("../x", False),
                                      ("a/../x", False), ("a\\x", False), ("C:x", False), ("a//x", False), ("", False)])
def test_safe_name(name, ok):
    assert _module().safe_name(name) is ok


@pytest.mark.parametrize("url, ok", [
    ("https://itchio-mirror.0123abcd.r2.cloudflarestorage.com/upload/x.zip?sig=1", True),
    ("https://w3g3a5v6.ssl.hwcdn.net/x.zip", False),
    ("http://itchio-mirror.0123abcd.r2.cloudflarestorage.com/x.zip", False),
    ("https://evil.example/itch.io/x.zip", False),
    ("https://itch.io.evil.example/x.zip", False),
])
def test_trusted_download_hosts(url, ok):
    assert _module().trusted_host(url) is ok


def test_download_stops_past_the_pinned_size(tmp_path):
    fetch = _module()

    class Response(io.BytesIO):
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Opener:
        def open(self, request, timeout=None):
            return Response(b"x" * 5000)

    with pytest.raises(fetch.FetchError):
        fetch.download("https://itch.io/x", tmp_path, 100, opener=Opener())
    assert fetch.download("https://itch.io/x", tmp_path, 5000, opener=Opener()).stat().st_size == 5000


def test_list_runs_offline(capsys):
    assert _module().main(["--list"]) == 0
    assert "CC0" in capsys.readouterr().out
