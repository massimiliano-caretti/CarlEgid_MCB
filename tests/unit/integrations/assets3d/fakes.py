"""
The public 3D catalogues played offline for the asset tests: their recorded answers (tests/fixtures/assets3d/,
recorded 2026-12-17 from api.polyhaven.com, ambientcg.com and api.sketchfab.com, trimmed, authors' names replaced)
and the files a download asks for, served by an httpx.MockTransport. Tiny glTF / GLB / JPEG files are made here.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import httpx

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "assets3d"
SKETCHFAB_UID = "c4f1c0a3a1b54f0e9b2f8a7d6e5c4b3a"          # an animated CC BY horse shaped like the recorded results


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def jpeg(size: int = 64) -> bytes:
    return b"\xff\xd8\xff\xe0" + b"\0" * max(0, size - 4)


def gltf_json(buffer: str = "model.bin", image: str = "textures/diff.jpg", animations=()) -> bytes:
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
           "accessors": [{"min": [-0.5, 0.0, -1.2], "max": [0.5, 1.6, 1.2], "count": 3, "type": "VEC3",
                          "componentType": 5126}],
           "buffers": [{"uri": buffer, "byteLength": 36}] if buffer else [{"byteLength": 36}],
           "images": [{"uri": image}] if image else [],
           "animations": [{"name": name, "channels": [], "samplers": []} for name in animations]}
    return json.dumps(doc).encode("utf-8")


def glb(animations=("Horse_Idle", "Horse_Walk", "Horse_Gallop")) -> bytes:
    """A well-formed glTF 2 binary: a JSON chunk (no external file) and a BIN chunk."""
    text = gltf_json(buffer="", image="", animations=animations)
    text += b" " * (-len(text) % 4)
    binary = b"\0" * 36
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(binary), 0x004E4942) + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def sketchfab_answer() -> dict:
    """The recorded search, plus an animated CC BY horse in the same shape (the live search timed out with the
    animated filter on 2026-12-17)."""
    answer = fixture("sketchfab_horse.json")
    model = json.loads(json.dumps(answer["results"][1]))
    model.update({"uid": SKETCHFAB_UID, "name": "Realistic Horse (walk, gallop)", "animationCount": 3,
                  "faceCount": 48000, "likeCount": 5, "viewerUrl": f"https://sketchfab.com/3d-models/{SKETCHFAB_UID}",
                  "tags": [{"name": "horse", "slug": "horse"}, {"name": "realistic", "slug": "realistic"}]})
    model["archives"] = {"glb": {"size": len(glb()), "type": "glb"}}
    answer["results"].append(model)
    return answer


class Catalogues:
    """The catalogues' APIs and file hosts; `files` maps a download URL to its bytes."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.files: dict[str, bytes] = {}
        self.polyhaven_files: dict = {}
        self.fail: set[str] = set()                      # hosts that answer 504

    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]

    def serve_polyhaven_model(self, asset_id: str = "ArmChair_01", tamper: str = "") -> dict:
        """A Poly Haven /files answer for a tiny glTF model, with sizes and MD5s; tamper: "md5" (a wrong MD5),
        "elf" (an executable named .jpg), "outside" (the model points out of its folder)."""
        base = f"https://dl.polyhaven.org/file/ph-assets/Models/gltf/1k/{asset_id}"
        image = "../../outside.jpg" if tamper == "outside" else "textures/diff.jpg"
        contents = {f"{asset_id}_1k.gltf": gltf_json(f"{asset_id}.bin", image),
                    f"{asset_id}.bin": b"\0" * 36,
                    "textures/diff.jpg": b"\x7fELF" + b"\0" * 60 if tamper == "elf" else jpeg()}

        def spec(name: str) -> dict:
            data = contents[name]
            url = f"{base}/{name}"
            self.files[url] = data
            md5 = hashlib.md5(data).hexdigest()
            return {"url": url, "size": len(data), "md5": "0" * 32 if tamper == "md5" and name.endswith(".bin")
                    else md5}

        main = spec(f"{asset_id}_1k.gltf")
        main["include"] = {name: spec(name) for name in (f"{asset_id}.bin", "textures/diff.jpg")}
        self.polyhaven_files = {"gltf": {"1k": {"gltf": main}}}
        return self.polyhaven_files

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url, host, path = str(request.url), request.url.host, request.url.path
        if host in self.fail:
            return httpx.Response(504, text="<html>504 Gateway Time-out</html>")
        if host == "api.polyhaven.com" and path == "/assets":
            listing = fixture("polyhaven_models.json") if request.url.params.get("t") == "models" else {}
            return httpx.Response(200, json=listing)
        if host == "api.polyhaven.com" and path.startswith("/files/"):
            return httpx.Response(200, json=self.polyhaven_files)
        if host == "ambientcg.com" and path == "/api/v2/full_json":
            return httpx.Response(200, json=fixture("ambientcg_wood_floor.json"))
        if host == "api.sketchfab.com" and path == "/v3/search":
            return httpx.Response(200, json=sketchfab_answer())
        if host == "api.sketchfab.com" and path.endswith("/download"):
            if request.headers.get("authorization") != "Token secret-token":
                return httpx.Response(401, json={"detail": "Invalid token"})
            url = "https://media.sketchfab.example/archives/model.glb"
            self.files[url] = glb()
            return httpx.Response(200, json={"glb": {"url": url, "size": len(self.files[url]), "expires": 300}})
        if url in self.files:
            return httpx.Response(200, content=self.files[url])
        return httpx.Response(404, text="not found")
