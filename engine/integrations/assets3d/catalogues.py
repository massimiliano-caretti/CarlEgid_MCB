"""
The public 3D catalogues find_3d_asset searches, read as data: each answer becomes a list of candidates, filtered to
what may be downloaded under a clear licence, and ranked CC0 first. Pure functions (no network: client.py fetches).

    Poly Haven  https://polyhaven.com     CC0: models (photoscanned, no animals, no rigs), HDRIs, textures
    ambientCG   https://ambientcg.com     CC0: PBR textures and HDRIs (its few 3D models are zips of OBJ: left out)
    Sketchfab   https://sketchfab.com     CC0 and CC BY models only (opt-in: assets3d.sketchfab; downloads need the
                                          person's API token); NonCommercial, NoDerivs, ShareAlike, Standard and
                                          Editorial licences are never offered

A candidate (dict, JSON-safe): id "<source>:<asset id>", source, kind (model | hdri | texture), name, author,
author_url, licence {"name", "url", "attribution"}, page, preview, format, size_bytes (None: known only when the
download is planned), polycount, animated, clips (names when the catalogue gives them), fidelity (realistic |
stylized | unknown), tags.

    polyhaven(listing, kind) / ambientcg(answer, kind) / sketchfab(answer) -> list[candidate]
    rank(candidates, query, animated, realistic, cc0_only) -> list[candidate]   filtered, best first
"""

from __future__ import annotations

import re

CC0 = {"name": "CC0 1.0 Universal", "url": "https://creativecommons.org/publicdomain/zero/1.0/", "attribution": False}
CC_BY = {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/", "attribution": True}
# Sketchfab's licences (GET /v3/licenses, 2026-12-17): the uid and the label its search answers carry -> ours
SKETCHFAB_LICENCES = {"7c23a1ba438d4306920229c12afcb5f9": CC0, "CC0 Public Domain": CC0,
                      "322a749bcfa841b29dff1e8a1bb74b0b": CC_BY, "CC Attribution": CC_BY}
KINDS = ("model", "hdri", "texture")
POLYHAVEN_TYPES = {"model": "models", "hdri": "hdris", "texture": "textures"}
AMBIENTCG_TYPES = {"hdri": "HDRI", "texture": "Material"}
AMBIENTCG_FILES = {"HDRI": "1K", "Material": "1K-JPG"}             # the download each kind takes (zip)
STYLIZED = {"lowpoly", "low", "poly", "stylized", "stylised", "cartoon", "toon", "voxel", "pixel", "chibi", "cute",
            "anime", "lego", "minecraft", "simple", "flat"}
REALISTIC = {"realistic", "photorealistic", "photoreal", "scan", "scanned", "photogrammetry", "3dscan", "hyperrealistic",
             "lifelike", "realism", "pbr"}
DETAILED_FACES = 20_000                    # a model of this many faces or more reads as detailed, not low-poly


def _words(text) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower().replace("_", " ").replace("-", " ")))


def _fidelity(name: str, tags, faces: int | None) -> str:
    words = _words(name)
    for tag in tags or ():
        words |= _words(tag)
    if words & STYLIZED or "low poly" in str(name).lower():
        return "stylized"
    if words & REALISTIC or (faces or 0) >= DETAILED_FACES:
        return "realistic"
    return "unknown"


def polyhaven(listing: dict, kind: str) -> list[dict]:
    """GET https://api.polyhaven.com/assets?t=<models|hdris|textures>: every asset is CC0."""
    out = []
    for asset_id, info in sorted((listing or {}).items()):
        if not isinstance(info, dict) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", str(asset_id)):
            continue
        authors = info.get("authors") if isinstance(info.get("authors"), dict) else {}
        tags = [str(t) for t in info.get("tags") or ()] + [str(c) for c in info.get("categories") or ()]
        out.append({"id": f"polyhaven:{asset_id}", "source": "polyhaven", "kind": kind,
                    "name": str(info.get("name") or asset_id), "author": ", ".join(sorted(authors)) or "Poly Haven",
                    "author_url": "", "licence": dict(CC0), "page": f"https://polyhaven.com/a/{asset_id}",
                    "preview": str(info.get("thumbnail_url") or ""),
                    "format": {"model": "gltf", "hdri": "hdr", "texture": "jpg"}[kind], "size_bytes": None,
                    "polycount": info.get("polycount") if isinstance(info.get("polycount"), int) else None,
                    "animated": False, "clips": [], "fidelity": "realistic", "tags": sorted(set(tags)),
                    "popularity": int(info.get("download_count") or 0)})
    return out


def ambientcg(answer: dict, kind: str) -> list[dict]:
    """GET https://ambientcg.com/api/v2/full_json?include=downloadData,tagData,imageData: every asset is CC0."""
    out = []
    wanted = AMBIENTCG_TYPES.get(kind)
    for asset in (answer or {}).get("foundAssets") or ():
        if not isinstance(asset, dict) or asset.get("dataType") != wanted:
            continue
        asset_id = str(asset.get("assetId") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", asset_id):
            continue
        downloads = [d for c in ((asset.get("downloadFolders") or {}).get("default") or {})
                     .get("downloadFiletypeCategories", {}).values() for d in c.get("downloads") or ()]
        chosen = next((d for d in downloads if d.get("attribute") == AMBIENTCG_FILES[wanted]
                       and d.get("filetype") == "zip"), None)
        if chosen is None or not isinstance(chosen.get("size"), int):
            continue                                       # no downloadable file of the size we take
        previews = asset.get("previewImage") or {}
        out.append({"id": f"ambientcg:{asset_id}", "source": "ambientcg", "kind": kind,
                    "name": str(asset.get("displayName") or asset_id), "author": "ambientCG", "author_url": "",
                    "licence": dict(CC0), "page": str(asset.get("shortLink") or f"https://ambientcg.com/a/{asset_id}"),
                    "preview": str(previews.get("256-PNG") or next(iter(previews.values()), "")), "format": "zip",
                    "size_bytes": chosen["size"], "download": str(chosen.get("downloadLink") or ""),
                    "polycount": None, "animated": False, "clips": [], "fidelity": "realistic",
                    "tags": sorted(str(t) for t in asset.get("tags") or ()),
                    "popularity": int(asset.get("downloadCount") or 0)})
    return out


def sketchfab(answer: dict) -> list[dict]:
    """GET https://api.sketchfab.com/v3/search?type=models&downloadable=true: downloadable CC0 / CC BY models only."""
    out = []
    for model in (answer or {}).get("results") or ():
        if not isinstance(model, dict) or model.get("isDownloadable") is not True:
            continue
        licence = model.get("license") or {}
        ours = SKETCHFAB_LICENCES.get(str(licence.get("uid"))) or SKETCHFAB_LICENCES.get(str(licence.get("label")))
        uid = str(model.get("uid") or "")
        if ours is None or not re.fullmatch(r"[0-9a-f]{32}", uid):
            continue
        archives = model.get("archives") or {}
        archive = next(((name, archives[name]) for name in ("glb", "gltf") if isinstance(archives.get(name), dict)),
                       None)
        if archive is None:
            continue
        user = model.get("user") or {}
        tags = [str(t.get("name")) for t in model.get("tags") or () if isinstance(t, dict)]
        images = sorted((i for i in (model.get("thumbnails") or {}).get("images") or () if isinstance(i, dict)),
                        key=lambda i: int(i.get("width") or 0))
        preview = next((i["url"] for i in images if int(i.get("width") or 0) >= 256), images[-1]["url"] if images
                       else "")
        faces = model.get("faceCount") if isinstance(model.get("faceCount"), int) else None
        out.append({"id": f"sketchfab:{uid}", "source": "sketchfab", "kind": "model",
                    "name": str(model.get("name") or uid), "author": str(user.get("displayName") or
                                                                         user.get("username") or "unknown author"),
                    "author_url": str(user.get("profileUrl") or ""), "licence": dict(ours),
                    "page": str(model.get("viewerUrl") or f"https://sketchfab.com/3d-models/{uid}"),
                    "preview": str(preview), "format": archive[0],
                    "size_bytes": archive[1].get("size") if isinstance(archive[1].get("size"), int) else None,
                    "polycount": faces, "animated": int(model.get("animationCount") or 0) > 0, "clips": [],
                    "fidelity": _fidelity(str(model.get("name") or ""), tags, faces), "tags": sorted(set(tags)),
                    "popularity": int(model.get("likeCount") or 0)})
    return out


def match(candidate: dict, query: str) -> int:
    """How well a candidate's name and tags hold the query's words: 3 all in the name, 2 all in name and tags, 1 some,
    0 none."""
    wanted = _words(query) - {"a", "an", "the", "3d", "model", "realistic", "animated"}
    if not wanted:
        return 1
    named = _words(candidate.get("name"))
    tagged = named.union(*(_words(t) for t in candidate.get("tags") or ()))
    # a plural or singular in the name or tags ("horses" for "horse")
    def has(word: str, words: set[str]) -> bool:
        return word in words or f"{word}s" in words or (word.endswith("s") and word[:-1] in words)

    if all(has(w, named) for w in wanted):
        return 3
    if all(has(w, tagged) for w in wanted):
        return 2
    return 1 if any(has(w, tagged) for w in wanted) else 0


def rank(candidates: list[dict], query: str, animated: bool = False, realistic: bool = False,
         cc0_only: bool = False, max_bytes: int | None = None) -> list[dict]:
    """
    The candidates that answer the query, best first: the ones holding every word of the query, CC0 before CC BY
    (no attribution needed), then the better name match, then animated ones when a moving thing is asked, then realistic ones when realism is asked, then the
    smaller download, then the more popular. Dropped: no word of the query, a CC BY one when cc0_only, one larger
    than max_bytes (its size known).
    """
    kept = []
    for candidate in candidates:
        score = match(candidate, query)
        if score == 0 or (cc0_only and candidate["licence"]["attribution"]):
            continue
        size = candidate.get("size_bytes")
        if max_bytes is not None and isinstance(size, int) and size > max_bytes:
            continue
        kept.append((score < 2, candidate["licence"]["attribution"], -score, animated and not candidate.get("animated"),
                     realistic and candidate.get("fidelity") != "realistic",
                     realistic and candidate.get("fidelity") == "stylized", size if isinstance(size, int) else 1 << 40,
                     -int(candidate.get("popularity") or 0), candidate["id"], candidate))
    kept.sort(key=lambda row: row[:-1])
    return [row[-1] for row in kept]
