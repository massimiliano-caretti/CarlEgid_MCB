"""
The Poly Haven library download (scripts/install/fetch_polyhaven.py, docs/SCENE3D.md), offline: a fake Poly Haven
API and download host on 127.0.0.1 stand in for the real ones (the client is told to trust only that address).
  - a run fetches one model (glTF + bin + texture), one HDRI and one texture set into polyhaven/, and index.json
    lists them with licence, name, tags, authors, metres, relative paths and MD5s;
  - a second run downloads nothing; a damaged file is fetched again; a type run alone keeps the others' entries;
  - the packed "arm" texture map is left out unless asked for (with_arm / --with-arm); a model with no glTF at
    the resolution is "unavailable": skipped and reported, not a failure, not in the index;
  - a file whose MD5 or size differs from /files is deleted and fails only its asset (never listed in the index);
  - an include path with "..", an absolute path or a backslash fails the asset and writes nothing outside;
  - an address or a redirect outside the trusted hosts is refused; a 503 is retried;
  - --list counts and sizes without downloading; --only and --limit narrow the run.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "install" / "fetch_polyhaven.py"


def _module():
    spec = importlib.util.spec_from_file_location("fetch_polyhaven_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakePolyHaven:
    """Serves /assets, /files/<id> and /dl/<name>; counts the downloads; can answer 503 or redirect."""

    def __init__(self):
        self.blobs: dict[str, bytes] = {}
        self.json: dict[str, object] = {}
        self.hits: dict[str, int] = {}
        self.fail_once: set[str] = set()
        self.redirects: dict[str, str] = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fake.hits[self.path] = fake.hits.get(self.path, 0) + 1
                if self.path in fake.fail_once:
                    fake.fail_once.discard(self.path)
                    self.send_response(503)
                    self.end_headers()
                    return
                if self.path in fake.redirects:
                    self.send_response(302)
                    self.send_header("Location", fake.redirects[self.path])
                    self.end_headers()
                    return
                if self.path in fake.json:
                    body = json.dumps(fake.json[self.path]).encode()
                elif self.path in fake.blobs:
                    body = fake.blobs[self.path]
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def blob(self, name: str, data: bytes, **override) -> dict:
        self.blobs[f"/dl/{name}"] = data
        spec = {"url": f"{self.base}/dl/{name}", "size": len(data), "md5": hashlib.md5(data).hexdigest()}
        spec.update(override)
        return spec

    def downloads(self) -> int:
        return sum(n for path, n in self.hits.items() if path.startswith("/dl/"))


@pytest.fixture
def fake():
    server = FakePolyHaven()
    gltf = server.blob("Chair_01_1k.gltf", b'{"asset": {"version": "2.0"}}')
    gltf["include"] = {"Chair_01.bin": server.blob("Chair_01.bin", b"\x00\x01" * 300),
                       "textures/Chair_01_diff_1k.jpg": server.blob("Chair_01_diff_1k.jpg", b"jpgchair" * 40)}
    server.json["/files/Chair_01"] = {"gltf": {"1k": {"gltf": gltf}, "4k": {"gltf": {"url": "x"}}}, "fbx": {}}
    server.json["/files/sky_01"] = {"hdri": {"1k": {"hdr": server.blob("sky_01_1k.hdr", b"#?RADIANCE" * 64),
                                                    "exr": server.blob("sky_01_1k.exr", b"exr")}}}
    server.json["/files/rock_01"] = {
        "Diffuse": {"1k": {"jpg": server.blob("rock_01_diff_1k.jpg", b"diff" * 100),
                           "png": server.blob("rock_01_diff_1k.png", b"png")}},
        "nor_gl": {"1k": {"jpg": server.blob("rock_01_nor_gl_1k.jpg", b"norm" * 100)}},
        "nor_dx": {"1k": {"jpg": server.blob("rock_01_nor_dx_1k.jpg", b"dx")}},
        "Rough": {"1k": {"jpg": server.blob("rock_01_rough_1k.jpg", b"rough" * 50)}},
        "arm": {"1k": {"jpg": server.blob("rock_01_arm_1k.jpg", b"arm" * 30)}},
        "Displacement": {"2k": {"jpg": server.blob("rock_01_disp_2k.jpg", b"disp")}}}
    server.json["/files/Books_01"] = {"blend": {"1k": {"blend": server.blob("Books_01.blend", b"blend")}}, "gltf": {}}
    server.json["/assets?t=models"] = {"Chair_01": {
        "name": "Chair 01", "type": 2, "categories": ["furniture"], "tags": ["chair", "wood"],
        "authors": {"Someone": "All"}, "dimensions": [500.0, 450.0, 1000.0]},
        "Books_01": {"name": "Books 01", "type": 2, "tags": [], "authors": {}}}
    server.json["/assets?t=hdris"] = {"sky_01": {"name": "Sky 01", "type": 0, "categories": ["outdoor"],
                                                 "tags": ["sky"], "authors": {"A": "photography", "B": "processing"}}}
    server.json["/assets?t=textures"] = {"rock_01": {"name": "Rock 01", "type": 1, "categories": ["rock"],
                                                     "tags": ["stone"], "authors": {"C": "All"},
                                                     "dimensions": [2000, 2000]}}
    yield server
    server.server.shutdown()
    server.server.server_close()


def _client(fetch, fake):
    return fetch.Client(api=fake.base, hosts={"127.0.0.1"}, schemes=("http",), retries=2, backoff=0)


def _run(fetch, fake, base, **kw):
    kw.setdefault("types", list(fetch.TYPES))
    return fetch.run(base, client=_client(fetch, fake), log=lambda *_: None, **kw)


def test_full_run_writes_files_and_index(tmp_path, fake):
    fetch = _module()
    summary = _run(fetch, fake, tmp_path)
    assert summary["done"] == 3 and not summary["failed"] and summary["bytes"] > 0
    assert set(summary["unavailable"]) == {"Books_01"} and summary["per_type"]["models"]["unavailable"] == 1
    root = tmp_path / "polyhaven"
    assert (root / "models/Chair_01/Chair_01_1k.gltf").is_file()
    assert (root / "models/Chair_01/Chair_01.bin").is_file()
    assert (root / "models/Chair_01/textures/Chair_01_diff_1k.jpg").is_file()
    assert (root / "hdris/sky_01.hdr").read_bytes().startswith(b"#?RADIANCE")
    assert sorted(p.name for p in (root / "textures/rock_01").iterdir()) == [
        "rock_01_diff_1k.jpg", "rock_01_nor_gl_1k.jpg", "rock_01_rough_1k.jpg"]
    assert not list(root.rglob("*.part")) and not list(root.glob(".index-*"))
    index = json.loads((root / "index.json").read_text())
    assert index["source"] == "polyhaven" and index["licence"] == "CC0 1.0 Universal"
    assert index["licence_url"] == "https://creativecommons.org/publicdomain/zero/1.0/"
    assert index["resolution"] == "1k" and index["fetched"].endswith("Z")
    chair, sky, rock = index["assets"]["Chair_01"], index["assets"]["sky_01"], index["assets"]["rock_01"]
    assert chair["type"] == "model" and chair["name"] == "Chair 01" and chair["tags"] == ["chair", "wood"]
    assert chair["dimensions_m"] == [0.5, 0.45, 1.0] and chair["authors"] == ["Someone"]
    assert chair["files"] == {"gltf": "models/Chair_01/Chair_01_1k.gltf"}
    assert set(chair["md5"]) == {"models/Chair_01/Chair_01_1k.gltf", "models/Chair_01/Chair_01.bin",
                                 "models/Chair_01/textures/Chair_01_diff_1k.jpg"}
    for rel, md5 in chair["md5"].items():
        assert hashlib.md5((root / rel).read_bytes()).hexdigest() == md5
    assert sky == {**sky, "type": "hdri", "files": {"hdr": "hdris/sky_01.hdr"}, "authors": ["A", "B"]}
    assert "dimensions_m" not in sky and "dimensions_m" not in rock
    assert rock["type"] == "texture" and rock["files"] == {
        "diffuse": "textures/rock_01/rock_01_diff_1k.jpg", "normal": "textures/rock_01/rock_01_nor_gl_1k.jpg",
        "rough": "textures/rock_01/rock_01_rough_1k.jpg"}
    assert "/dl/rock_01_nor_dx_1k.jpg" not in fake.hits and "/dl/sky_01_1k.exr" not in fake.hits
    assert "/dl/rock_01_arm_1k.jpg" not in fake.hits and "/dl/Books_01.blend" not in fake.hits
    assert "Books_01" not in index["assets"] and not (root / "models/Books_01").exists()


def test_arm_map_only_when_asked(tmp_path, fake, monkeypatch, capsys):
    fetch = _module()
    summary = _run(fetch, fake, tmp_path, types=["textures"], with_arm=True)
    assert summary["done"] == 1 and fake.hits["/dl/rock_01_arm_1k.jpg"] == 1
    rock = json.loads((tmp_path / "polyhaven/index.json").read_text())["assets"]["rock_01"]
    assert rock["files"]["arm"] == "textures/rock_01/rock_01_arm_1k.jpg"
    client = _client(fetch, fake)
    monkeypatch.setattr(fetch, "Client", lambda: client)
    assert fetch.main(["--types", "models", "--dir", str(tmp_path / "b")]) == 0      # unavailable is not a failure
    out = capsys.readouterr().out
    assert "unavailable Books_01: no 1k glTF published" in out and "0 failed" in out


def test_second_run_skips_and_damage_is_refetched(tmp_path, fake):
    fetch = _module()
    _run(fetch, fake, tmp_path)
    before = fake.downloads()
    again = _run(fetch, fake, tmp_path)
    assert again["skipped"] == 3 and again["done"] == 0 and again["bytes"] == 0 and fake.downloads() == before
    hdr = tmp_path / "polyhaven/hdris/sky_01.hdr"
    hdr.write_bytes(b"damaged")
    third = _run(fetch, fake, tmp_path)
    assert third["done"] == 1 and fake.downloads() == before + 1 and hdr.read_bytes().startswith(b"#?RADIANCE")


def test_one_type_keeps_the_other_entries(tmp_path, fake):
    fetch = _module()
    _run(fetch, fake, tmp_path)
    _run(fetch, fake, tmp_path, types=["hdris"])
    assert set(json.loads((tmp_path / "polyhaven/index.json").read_text())["assets"]) == {
        "Chair_01", "sky_01", "rock_01"}


@pytest.mark.parametrize("case", ["md5", "size_larger", "size_smaller"])
def test_mismatch_deletes_the_file_and_fails_only_that_asset(tmp_path, fake, case):
    fetch = _module()
    hdr = fake.json["/files/sky_01"]["hdri"]["1k"]["hdr"]
    if case == "md5":
        hdr["md5"] = "0" * 32
    else:
        hdr["size"] += 5 if case == "size_larger" else -5
    summary = _run(fetch, fake, tmp_path)
    assert set(summary["failed"]) == {"sky_01"} and summary["done"] == 2
    assert not (tmp_path / "polyhaven/hdris/sky_01.hdr").exists()
    assert not list((tmp_path / "polyhaven").rglob("*.part"))
    assert "sky_01" not in json.loads((tmp_path / "polyhaven/index.json").read_text())["assets"]


@pytest.mark.parametrize("name", ["../escape.bin", "/tmp/abs.bin", "textures\\evil.jpg", "a/../../escape.bin",
                                  "C:evil.bin"])
def test_unsafe_include_paths_are_refused(tmp_path, fake, name):
    fetch = _module()
    fake.json["/files/Chair_01"]["gltf"]["1k"]["gltf"]["include"][name] = fake.blob("evil.bin", b"evil")
    summary = _run(fetch, fake, tmp_path, types=["models"])
    assert "unsafe" in summary["failed"]["Chair_01"]
    assert "/dl/evil.bin" not in fake.hits
    assert not [p for p in tmp_path.rglob("*") if p.name in ("escape.bin", "abs.bin", "evil.bin")]
    assert "Chair_01" not in json.loads((tmp_path / "polyhaven/index.json").read_text())["assets"]


def test_other_hosts_and_redirects_are_refused(tmp_path, fake):
    fetch = _module()
    fake.json["/files/sky_01"]["hdri"]["1k"]["hdr"]["url"] = "https://evil.example/sky_01_1k.hdr"
    port = fake.base.rsplit(":", 1)[1]
    fake.redirects["/dl/rock_01_diff_1k.jpg"] = f"http://localhost:{port}/dl/rock_01_diff_1k.jpg"
    summary = _run(fetch, fake, tmp_path)
    assert set(summary["failed"]) == {"sky_01", "rock_01"} and summary["done"] == 1
    assert "refused" in summary["failed"]["sky_01"] and "redirect" in summary["failed"]["rock_01"]
    assert not (tmp_path / "polyhaven/textures/rock_01/rock_01_diff_1k.jpg").exists()


@pytest.mark.parametrize("url, ok", [
    ("https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/1k/x_1k.hdr", True),
    ("https://api.polyhaven.com/files/x", True),
    ("http://dl.polyhaven.org/file/x.hdr", False),
    ("https://dl.polyhaven.org.evil.example/x.hdr", False),
    ("https://evil.example/dl.polyhaven.org/x.hdr", False),
    ("https://user:pw@dl.polyhaven.org/x.hdr", False),
    ("file:///etc/passwd", False),
])
def test_real_trusted_hosts(url, ok):
    assert _module().Client().allowed(url) is ok


def test_server_errors_are_retried(tmp_path, fake):
    fetch = _module()
    fake.fail_once |= {"/files/sky_01", "/dl/sky_01_1k.hdr"}
    summary = _run(fetch, fake, tmp_path, types=["hdris"])
    assert summary["done"] == 1 and not summary["failed"]
    assert fake.hits["/dl/sky_01_1k.hdr"] == 2


def test_list_counts_and_sizes_without_downloading(tmp_path, fake, monkeypatch, capsys):
    fetch = _module()
    summary = _run(fetch, fake, tmp_path, list_only=True)
    expected = sum(len(fake.blobs[p]) for p in ("/dl/Chair_01_1k.gltf", "/dl/Chair_01.bin", "/dl/Chair_01_diff_1k.jpg",
                                                  "/dl/sky_01_1k.hdr", "/dl/rock_01_diff_1k.jpg",
                                                  "/dl/rock_01_nor_gl_1k.jpg", "/dl/rock_01_rough_1k.jpg"))
    assert summary["bytes"] == expected and summary["per_type"]["models"]["assets"] == 1
    assert summary["per_type"]["models"]["unavailable"] == ["Books_01"] and not summary["failed"]
    with_arm = _run(fetch, fake, tmp_path, list_only=True, types=["textures"], with_arm=True)
    assert with_arm["bytes"] == sum(len(fake.blobs[f"/dl/rock_01_{m}_1k.jpg"]) for m in ("diff", "nor_gl", "rough", "arm"))
    assert fake.downloads() == 0 and not (tmp_path / "polyhaven").exists()
    client = _client(fetch, fake)
    monkeypatch.setattr(fetch, "Client", lambda: client)
    assert fetch.main(["--list", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "models: 1 assets" in out and "total:" in out and fake.downloads() == 0


def test_only_and_limit_narrow_the_run(tmp_path, fake, monkeypatch):
    fetch = _module()
    fake.json["/assets?t=hdris"]["sky_02"] = {"name": "Sky 02", "tags": [], "authors": {}}
    fake.json["/files/sky_02"] = {"hdri": {"1k": {"hdr": fake.blob("sky_02_1k.hdr", b"#?RADIANCE2")}}}
    summary = _run(fetch, fake, tmp_path, only={"sky_02", "rock_01"})
    assert summary["done"] == 2 and not (tmp_path / "polyhaven/hdris/sky_01.hdr").exists()
    client = _client(fetch, fake)
    monkeypatch.setattr(fetch, "Client", lambda: client)
    assert fetch.main(["--types", "hdris", "--limit", "1", "--dir", str(tmp_path / "b")]) == 0
    assert set(json.loads((tmp_path / "b/polyhaven/index.json").read_text())["assets"]) == {"sky_01"}


def test_resolution_folder_and_default_dir(tmp_path, monkeypatch):
    fetch = _module()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert fetch.default_dir() == tmp_path / "carlegid" / "assets3d"
    assert fetch.library_dir(tmp_path, "1k").name == "polyhaven"
    assert fetch.library_dir(tmp_path, "2k").name == "polyhaven_2k"
    with pytest.raises(SystemExit):
        fetch.main(["--types", "sounds", "--list"])


@pytest.mark.parametrize("name, ok", [("a/b.jpg", True), ("b.bin", True), ("/etc/x", False), ("../x", False),
                                      ("a/../x", False), ("a\\x", False), ("C:x", False), ("a//x", False), ("", False)])
def test_safe_name(name, ok):
    assert _module().safe_name(name) is ok
