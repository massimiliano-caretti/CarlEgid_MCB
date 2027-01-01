"""
One 3D asset downloaded into the person's 3D library (fetch_3d_asset, only after their OK in the permission dialog:
engine/tools/media/assets3d.py asks). The files are untrusted data from the web, so every one is checked before it
is kept, and Blender only ever imports them (no script of an asset runs: --factory-startup --disable-autoexec, the
sandbox with no network; .blend files, which can hold Python, are never taken).

    plan(context, item, token) -> list[dict]      the files: {"url", "rel", "size", "md5"?, "role"}
    download(context, files, folder, cap) -> {rel: sha256}   each file streamed to its place (https only, the size
                                                  published or the cap, the MD5 when published, else refused)
    check(folder, files) -> {"files": {...}, "animations", "approx_size_m"}   what each file is, by its bytes:
                                                  glTF 2 JSON or binary with no path out of the folder and no
                                                  address on the web, images, HDR / EXR; an executable never; a ZIP
                                                  only with safe names, no links, no bomb, only the maps it needs
    entry(item, kept, query, sizes) -> dict       the library index entry (assets_user.py)

Formats kept: glTF / GLB models (FBX, OBJ, USD and .blend are left out), HDR / EXR skies, JPG / PNG maps.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import stat
import zipfile
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from engine.integrations.assets3d.client import USER_AGENT, CatalogueError, get_json

POLYHAVEN_MAPS = {"Diffuse": "diffuse", "nor_gl": "normal", "Rough": "rough", "AO": "ao", "Displacement": "displacement"}
AMBIENTCG_MAPS = {"_Color": "diffuse", "_NormalGL": "normal", "_Roughness": "rough", "_AmbientOcclusion": "ao",
                  "_Displacement": "displacement"}
MAGIC = {".glb": (b"glTF",), ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
         ".hdr": (b"#?RADIANCE", b"#?RGBE"), ".exr": (b"\x76\x2f\x31\x01",), ".ktx2": (b"\xabKTX 20\xbb",),
         ".webp": (b"RIFF",)}
KEPT = frozenset({".gltf", ".bin", *MAGIC})
EXECUTABLE = (b"\x7fELF", b"MZ", b"#!", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"PK\x03\x04")
ZIP_MEMBERS = 300
ZIP_RATIO = 200                          # a member that unpacks to more than this many times its packed size: a bomb
MAX_GLTF_JSON = 64 * 1024 * 1024
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. ()+-]{0,127}")


class Refused(Exception):
    """The asset cannot be kept (unsafe, wrong type, wrong size or hash, not downloadable): nothing is stored."""


def safe_rel(name: str) -> bool:
    """A relative path that stays inside its folder: no absolute path, no "..", no backslash, no drive, plain names."""
    if not name or len(name) > 240 or "\\" in name or name.startswith("/") or ":" in name:
        return False
    return all(part not in ("", ".", "..") and SAFE_NAME.fullmatch(part) for part in name.split("/"))


def _https(url: str) -> str:
    if urlsplit(str(url)).scheme != "https":
        raise Refused(f"not an https address: {str(url)[:80]}")
    return str(url)


def _name_of(url: str) -> str:
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1])


def _file(spec: dict, rel: str, role: str) -> dict:
    if not isinstance(spec, dict) or not isinstance(spec.get("url"), str) or not safe_rel(rel):
        raise Refused(f"unsafe or missing file {rel!r}")
    size, md5 = spec.get("size"), spec.get("md5")
    if not isinstance(size, int) or size < 0:
        raise Refused(f"{rel}: no published size")
    out = {"url": _https(spec["url"]), "rel": rel, "size": size, "role": role}
    if isinstance(md5, str) and re.fullmatch(r"[0-9a-f]{32}", md5):
        out["md5"] = md5
    return out


async def plan(context: Any, item: dict, token: str = "") -> list[dict]:
    """The files to download for a candidate (catalogues.py), with their sizes; Refused when there is none."""
    source, asset_id = item["source"], item["id"].split(":", 1)[1]
    if source == "polyhaven":
        files = await get_json(context, "polyhaven", f"https://api.polyhaven.com/files/{asset_id}")
        if not isinstance(files, dict):
            raise Refused("Poly Haven gave no file list")
        if item["kind"] == "model":
            gltf = ((files.get("gltf") or {}).get("1k") or {}).get("gltf")
            if not isinstance(gltf, dict):
                raise Refused("no 1k glTF published")
            main = _name_of(gltf.get("url", ""))
            if not main.endswith(".gltf"):
                raise Refused(f"unexpected model file {main!r}")
            out = [_file(gltf, main, "gltf")]
            out += [_file(spec, name, "include") for name, spec in sorted((gltf.get("include") or {}).items())]
        elif item["kind"] == "hdri":
            hdr = ((files.get("hdri") or {}).get("1k") or {}).get("hdr")
            out = [_file(hdr, f"{asset_id}_1k.hdr", "hdr")] if isinstance(hdr, dict) else []
        else:
            out = []
            for source_map, role in POLYHAVEN_MAPS.items():
                jpg = ((files.get(source_map) or {}).get("1k") or {}).get("jpg")
                if isinstance(jpg, dict):
                    out.append(_file(jpg, _name_of(jpg.get("url", "")), role))
        if not out:
            raise Refused(f"Poly Haven publishes no 1k file of {asset_id}")
    elif source == "ambientcg":
        out = [{"url": _https(item.get("download", "")), "rel": f"{asset_id}.zip", "size": item["size_bytes"],
                "role": "zip"}]
    elif source == "sketchfab":
        if not token:
            raise Refused("a Sketchfab download needs the owner's Sketchfab API token")
        answer = await get_json(context, "sketchfab", f"https://api.sketchfab.com/v3/models/{asset_id}/download",
                                headers={"Authorization": f"Token {token}"})
        glb = (answer or {}).get("glb") if isinstance(answer, dict) else None
        if not isinstance(glb, dict) or not isinstance(glb.get("url"), str):
            raise Refused("Sketchfab offers no GLB of this model")
        size = glb.get("size") if isinstance(glb.get("size"), int) else item.get("size_bytes")
        out = [{"url": _https(glb["url"]), "rel": "model.glb", "size": size, "role": "glb", "unsure_size": True}]
    else:
        raise Refused(f"unknown catalogue {source!r}")
    if len({f["rel"] for f in out}) != len(out):
        raise Refused("two files share one path")
    return out


async def download(context: Any, files: list[dict], folder: Path, cap: int) -> dict[str, str]:
    """Each file streamed into folder/rel: https only (redirects too), at most its published size (or the cap), its
    MD5 checked when published. Returns {rel: sha256}. Refused (and the partial file removed) otherwise."""
    import httpx

    from engine.core.platform.bounded_download import DownloadStatusError, DownloadTooLarge, download_to_file
    from engine.core.platform.http_client import make_client
    from engine.integrations.assets3d import client as http
    from engine.tools.web.web import network_limits

    if sum(int(f.get("size") or 0) for f in files) > cap:
        raise Refused(f"larger than the limit of {cap // 2 ** 20} MB")

    async def https_only(request: httpx.Request) -> None:          # a redirect to plain http is refused too
        if request.url.scheme != "https":
            raise PermissionError(f"refused a non-https address ({request.url.host})")

    limits = network_limits(context)
    hooks = dict(limits.pop("event_hooks", {}) or {})
    hooks["request"] = [https_only, *hooks.get("request", [])]
    options: dict[str, Any] = {"headers": {"User-Agent": USER_AGENT}, "follow_redirects": True,
                               "event_hooks": hooks, **limits}
    if http.TRANSPORT is not None:
        options["transport"] = http.TRANSPORT
    hashes: dict[str, str] = {}
    async with make_client("stream", **options) as session:
        for item in files:
            target = folder / item["rel"]
            target.parent.mkdir(parents=True, exist_ok=True)
            limit = cap if item.get("unsure_size") or not item.get("size") else min(cap, int(item["size"]))
            try:
                _path, size = await download_to_file(session, item["url"], target, max_bytes=limit)
            except DownloadTooLarge as exc:
                raise Refused(f"{item['rel']}: larger than published or allowed ({limit} bytes)") from exc
            except (DownloadStatusError, httpx.HTTPStatusError) as exc:
                raise Refused(f"{item['rel']}: the server refused the download ({exc})") from exc
            except (httpx.HTTPError, PermissionError) as exc:
                raise Refused(f"{item['rel']}: download failed ({type(exc).__name__}: {exc})") from exc
            if item.get("size") and not item.get("unsure_size") and size != int(item["size"]):
                raise Refused(f"{item['rel']}: {size} bytes, {item['size']} published")
            data_hashes = _hashes(target)
            if item.get("md5") and data_hashes[0] != item["md5"]:
                raise Refused(f"{item['rel']}: its MD5 is not the one published (a damaged or changed file)")
            hashes[item["rel"]] = data_hashes[1]
    return hashes


def _hashes(path: Path) -> tuple[str, str]:
    md5, sha = hashlib.md5(usedforsecurity=False), hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            md5.update(block)
            sha.update(block)
    return md5.hexdigest(), sha.hexdigest()


def sniff(path: Path) -> None:
    """The file is what its name says (by its first bytes); never an executable. Refused otherwise."""
    suffix = path.suffix.lower()
    if suffix not in KEPT:
        raise Refused(f"{path.name}: not a kind of file the 3D library keeps")
    with path.open("rb") as handle:
        head = handle.read(16)
    if suffix != ".bin" and head.startswith(EXECUTABLE):
        raise Refused(f"{path.name}: an executable or an archive, not a {suffix} file")
    if suffix == ".bin" and head.startswith(EXECUTABLE[:6]):
        raise Refused(f"{path.name}: an executable, not glTF buffer data")
    wanted = MAGIC.get(suffix)
    if wanted and not head.startswith(wanted):
        raise Refused(f"{path.name}: its bytes are not a {suffix} file")
    if suffix == ".webp" and head[8:12] != b"WEBP":
        raise Refused(f"{path.name}: its bytes are not a .webp file")


def gltf_json(path: Path) -> dict:
    """The glTF 2 JSON of a .gltf or .glb (the header, version and length of a GLB checked); Refused otherwise."""
    import struct

    size = path.stat().st_size
    with path.open("rb") as handle:
        if path.suffix.lower() == ".glb":
            head = handle.read(20)
            if len(head) < 20:
                raise Refused(f"{path.name}: too short for a GLB")
            magic, version, total, length, kind = struct.unpack("<4sIIII", head)
            if magic != b"glTF" or version != 2 or total != size or kind != 0x4E4F534A or 20 + length > size:
                raise Refused(f"{path.name}: not a well-formed glTF 2 binary")
            data = handle.read(min(length, MAX_GLTF_JSON + 1))
        else:
            data = handle.read(MAX_GLTF_JSON + 1)
    if not data or len(data) > MAX_GLTF_JSON:
        raise Refused(f"{path.name}: no glTF JSON, or too large")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Refused(f"{path.name}: its glTF JSON is unreadable") from exc
    if not isinstance(doc, dict) or not str((doc.get("asset") or {}).get("version", "")).startswith("2"):
        raise Refused(f"{path.name}: not glTF 2")
    return doc


def check_gltf(path: Path, folder: Path) -> dict:
    """The model's references stay in the folder: every buffer and image is embedded (data:), in the GLB, or a
    safe relative path to a file that was downloaded with it; never a web address or a path out of the folder."""
    doc = gltf_json(path)
    for group in ("buffers", "images"):
        for entry in doc.get(group) or ():
            uri = entry.get("uri") if isinstance(entry, dict) else None
            if uri is None or str(uri).startswith("data:"):
                continue
            rel = unquote(str(uri))
            if not safe_rel(rel) or not (path.parent / rel).resolve().is_relative_to(folder.resolve()):
                raise Refused(f"{path.name}: refers to {str(uri)[:60]!r}, outside its own files")
            if not (path.parent / rel).is_file():
                raise Refused(f"{path.name}: refers to {rel!r}, which was not published with it")
    return doc


def unzip(archive: Path, folder: Path, roles: dict[str, str], cap: int) -> dict[str, str]:
    """
    The maps (or the sky) a ZIP holds, flattened into folder: {role: name}. Refused for an unsafe name (absolute,
    "..", a backslash), a link, too many members, a member that unpacks to more than ZIP_RATIO times its size or
    the whole to more than the cap. Members of other kinds (previews, material files) are skipped, never run.
    """
    found: dict[str, str] = {}
    total = 0
    try:
        with zipfile.ZipFile(archive) as bundle:
            members = bundle.infolist()
            if len(members) > ZIP_MEMBERS:
                raise Refused(f"{archive.name}: {len(members)} members")
            for member in members:
                name = member.filename
                if not safe_rel(name.rstrip("/")):
                    raise Refused(f"{archive.name}: unsafe member name {name[:80]!r}")
                if stat.S_ISLNK(member.external_attr >> 16):
                    raise Refused(f"{archive.name}: a link inside ({name[:80]!r})")
                if member.is_dir():
                    continue
                base = name.rsplit("/", 1)[-1]
                role = next((r for key, r in roles.items() if key in base), "")
                if not role or role in found or Path(base).suffix.lower() not in MAGIC:
                    continue
                total += member.file_size
                if total > cap or member.file_size > ZIP_RATIO * max(1, member.compress_size):
                    raise Refused(f"{archive.name}: unpacks to too much ({name[:60]!r})")
                with bundle.open(member) as source, (folder / base).open("wb") as target:
                    written = 0
                    for block in iter(lambda: source.read(1 << 20), b""):
                        written += len(block)
                        if written > member.file_size:
                            raise Refused(f"{archive.name}: {name[:60]!r} is larger than it says")
                        target.write(block)
                sniff(folder / base)
                found[role] = base
    except zipfile.BadZipFile as exc:
        raise Refused(f"{archive.name}: not a readable ZIP") from exc
    return found


@lru_cache(maxsize=1)
def _model_reader():
    """scripts/install/assets3d_index.py: the one reader of glTF files (standard library, nothing run), shared with
    the installer that indexes the Quaternius packs. None when it is not there."""
    path = Path(__file__).resolve().parents[3] / "scripts" / "install" / "assets3d_index.py"
    spec = importlib.util.spec_from_file_location("carlegid_assets3d_index", path)
    if spec is None or spec.loader is None or not path.is_file():
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(folder: Path, files: list[dict], kind: str, cap: int) -> dict:
    """What was downloaded, checked: {"files": {role: path}, "animations": [...], "approx_size_m": [...] | None}."""
    for item in files:
        if item["role"] != "zip":
            sniff(folder / item["rel"])
    out: dict = {"files": {}, "animations": [], "approx_size_m": None}
    if kind == "model":
        main = next(f for f in files if f["role"] in ("gltf", "glb"))
        doc = check_gltf(folder / main["rel"], folder)
        out["files"] = {main["role"]: main["rel"]}
        reader = _model_reader()
        if reader is not None:
            out["animations"] = reader.gltf_animations(doc)
            out["approx_size_m"] = reader.gltf_size_m(doc)
        return out
    zipped = next((f for f in files if f["role"] == "zip"), None)
    if zipped is not None:
        roles = {"HDR": "hdr", ".exr": "hdr", ".hdr": "hdr"} if kind == "hdri" else AMBIENTCG_MAPS
        found = unzip(folder / zipped["rel"], folder, roles, cap)
        (folder / zipped["rel"]).unlink(missing_ok=True)
        if kind == "hdri":
            found = {"hdr": found["hdr"]} if "hdr" in found else {}
        elif "diffuse" not in found:
            found = {}
        if not found:
            raise Refused("the archive holds none of the files a 3D scene uses")
        out["files"] = found
        return out
    out["files"] = {f["role"]: f["rel"] for f in files}
    return out


def entry(item: dict, kept: dict, query: str, hashes: dict, prefix: str, size: int) -> dict:
    """The library index entry (assets_user.py) of a checked download; prefix: its folder in the library."""
    from engine.formats.scene3d.assets_user import clip_roles
    from engine.formats.scene3d.library import match_item

    key = match_item(query)[0] or match_item(item["name"])[0]
    record = {"type": item["kind"], "name": item["name"], "tags": list(item.get("tags") or ())[:40],
              "item": key if item["kind"] == "model" else "", "query": query, "source": item["source"],
              "source_id": item["id"].split(":", 1)[1], "page": item["page"], "author": item["author"],
              "author_url": item.get("author_url") or "", "licence": item["licence"]["name"],
              "licence_url": item["licence"]["url"], "attribution": bool(item["licence"]["attribution"]),
              "fidelity": item.get("fidelity") or "unknown", "bytes": int(size), "fetched": date.today().isoformat(),
              "files": {role: f"{prefix}/{rel}" for role, rel in kept["files"].items()},
              "sha256": {f"{prefix}/{rel}": digest for rel, digest in sorted(hashes.items())}}
    if item["kind"] == "model":
        record["animations"] = list(kept.get("animations") or ())
        record["clip_roles"] = clip_roles(record["animations"])
        record["turn_deg"] = 90.0                     # glTF faces +Z, imported facing -Y: turned to the composer's +X
        if kept.get("approx_size_m"):
            record["approx_size_m"] = list(kept["approx_size_m"])
    return record


__all__ = ["CatalogueError", "Refused", "check", "download", "entry", "plan", "safe_rel", "sniff", "unzip"]
