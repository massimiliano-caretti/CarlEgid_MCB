"""
Fetch the pinned CC0 3D asset packs used by the 3D scenes (docs/SCENE3D_ACTORS.md), once, outside the repository.

    python scripts/install/fetch_3d_assets.py [--dir DIR] [--pack NAME] [--from-file ZIP] [--list] [--force]
                                              [--index-only]

  - the packs and their pins are in assets3d_manifest.json next to this script (today eight Quaternius packs, all
    CC0: the Universal Animation Library, animated fish and farm animals, two nature packs, cars, farm buildings and
    the Downtown City MegaKit; docs/SCENE3D.md); nothing else can be fetched;
  - the archive is downloaded from the pack's official store page (itch.io, the page quaternius.com links to: a
    free "name your own price" file, no account) into a NEW empty folder, and refused unless its size and SHA-256
    are the pinned ones (--from-file ZIP: a copy the owner downloaded by hand, checked the same way);
  - the archive is read as data only: just the files the pin lists are copied out (no extractall, no links, no
    absolute paths, no "..", size limits), each checked against its own pinned SHA-256; nothing in it is ever run;
  - the result goes to <dir>/<pack target>/ in one rename, with a manifest.json (source, licence, hashes, files) that
    the Blender kits check before they use anything. Default dir: ~/.local/share/carlegid/assets3d;
  - after every run (and alone with --index-only) <dir>/quaternius/index.json, the catalogue of the installed models
    for the scene composer, is rebuilt from the installed files (assets3d_index.py next to this script).

Standard library only; the engine is not imported.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from http.cookiejar import CookieJar
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "assets3d_manifest.json"
CHUNK = 1024 * 1024
TIMEOUT_S = 60
MAX_ARCHIVE = 512 * 1024 * 1024
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) asset-fetch"
TRUSTED_DOWNLOAD_HOSTS = (re.compile(r"^itchio-mirror\.[0-9a-f]+\.r2\.cloudflarestorage\.com$"),
                          re.compile(r"^([a-z0-9-]+\.)*itch\.zone$"), re.compile(r"^([a-z0-9-]+\.)*itch\.io$"))
CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"|csrf_token"\s+value="([^"]+)"')


class FetchError(RuntimeError):
    """The pack could not be fetched or did not match its pins (nothing was installed)."""


def default_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "carlegid" / "assets3d"


def load_packs(path: Path = MANIFEST) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["packs"]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def trusted_host(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and any(p.match(parts.hostname or "") for p in TRUSTED_DOWNLOAD_HOSTS)


def itch_file_url(store: str, upload_id: int, opener=None) -> str:
    """The short-lived signed URL of a free itch.io upload (what the page's "Download" button asks for)."""
    if not store.startswith("https://") or not urllib.parse.urlsplit(store).hostname.endswith(".itch.io"):
        raise FetchError(f"not an itch.io store page: {store}")
    opener = opener or urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    opener.addheaders = [("User-Agent", USER_AGENT)]
    with opener.open(store, timeout=TIMEOUT_S) as page:
        html = page.read(4 * CHUNK).decode("utf-8", "replace")
    found = CSRF.search(html)
    if not found:
        raise FetchError("the store page has no download form (did the page change?)")
    token = found.group(1) or found.group(2)
    query = urllib.parse.urlencode({"source": "view_game", "as_props": 1, "after_download_lightbox": "true"})
    request = f"{store.rstrip('/')}/file/{int(upload_id)}?{query}"
    with opener.open(request, urllib.parse.urlencode({"csrf_token": token}).encode(), timeout=TIMEOUT_S) as answer:
        reply = json.loads(answer.read(CHUNK).decode("utf-8"))
    url = reply.get("url", "") if isinstance(reply, dict) else ""
    if not trusted_host(url):
        raise FetchError(f"the store answered with an unexpected download address: {url[:80]!r}")
    return url


def download(url: str, folder: Path, size: int, opener=None) -> Path:
    """Stream url into folder/archive.zip, refusing anything larger than the pinned size."""
    target = folder / "archive.zip"
    opener = opener or urllib.request.build_opener()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    total = 0
    with opener.open(request, timeout=TIMEOUT_S) as response, target.open("wb") as out:
        declared = response.headers.get("Content-Length")
        if declared and int(declared) != size:
            raise FetchError(f"the archive is {declared} bytes, the pin says {size}")
        for block in iter(lambda: response.read(CHUNK), b""):
            total += len(block)
            if total > min(size, MAX_ARCHIVE):
                raise FetchError("the archive is larger than its pin")
            out.write(block)
    return target


def check_archive(path: Path, pack: dict) -> None:
    if path.stat().st_size != pack["size"]:
        raise FetchError(f"archive size {path.stat().st_size} != pinned {pack['size']}")
    digest = sha256_of(path)
    if digest != pack["sha256"]:
        raise FetchError(f"archive SHA-256 {digest} != pinned {pack['sha256']}: refused")


def safe_name(name: str) -> bool:
    """A relative path inside the target: no absolute path, no drive, no "..", no backslash tricks."""
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return False
    parts = name.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def extract(archive: Path, pack: dict, folder: Path) -> dict[str, dict]:
    """Copy out only the pinned files (data only, checked), into folder; returns {relative path: {size, sha256}}."""
    wanted = pack["files"]
    done: dict[str, dict] = {}
    with zipfile.ZipFile(archive) as zf:
        entries = {info.filename: info for info in zf.infolist()}
        for name, pin in wanted.items():
            info = entries.get(name)
            if info is None:
                raise FetchError(f"{name} is missing from the archive")
            kind = stat.S_IFMT(info.external_attr >> 16)          # 0 when the archiver recorded no file type
            if info.is_dir() or kind not in (0, stat.S_IFREG):
                raise FetchError(f"{name} is not a regular file")
            if not safe_name(pin["to"]) or info.file_size != pin["size"]:
                raise FetchError(f"{name}: unsafe target or unexpected size")
            target = folder / pin["to"]
            target.parent.mkdir(parents=True, exist_ok=True)
            digest, written = hashlib.sha256(), 0
            with zf.open(info) as source, target.open("wb") as out:
                for block in iter(lambda: source.read(CHUNK), b""):
                    written += len(block)
                    if written > pin["size"]:
                        raise FetchError(f"{name} grows past its pinned size")
                    digest.update(block)
                    out.write(block)
            if digest.hexdigest() != pin["sha256"]:
                raise FetchError(f"{name}: SHA-256 does not match its pin")
            done[pin["to"]] = {"size": written, "sha256": pin["sha256"]}
    return done


def installed(pack: dict, base: Path) -> bool:
    """True when the pack is already in place and every file still matches its pin."""
    folder = base / pack["target"]
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if manifest.get("sha256") != pack["sha256"]:
        return False
    for pin in pack["files"].values():
        path = folder / pin["to"]
        if not path.is_file() or path.is_symlink() or sha256_of(path) != pin["sha256"]:
            return False
    return True


def install(name: str, pack: dict, base: Path, archive: Path | None = None, force: bool = False,
            log=print) -> Path:
    """Fetch (or take `archive`), verify, extract and put the pack in place; returns its folder."""
    final = base / pack["target"]
    if not force and installed(pack, base):
        log(f"{name}: already installed in {final}")
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".download-{name}-", dir=final.parent))
    try:
        if archive is None:
            log(f"{name}: asking {pack['store']} for the free file {pack['upload_name']!r}")
            url = itch_file_url(pack["store"], pack["upload_id"])
            log(f"{name}: downloading {pack['size'] / 1e6:.1f} MB from {urllib.parse.urlsplit(url).hostname}")
            archive = download(url, work, pack["size"])
            source = pack["store"]
        else:
            source = f"local file {archive.name} (downloaded by hand from {pack['store']})"
        check_archive(archive, pack)
        staged = work / "pack"
        staged.mkdir()
        files = extract(archive, pack, staged)
        (staged / "manifest.json").write_text(json.dumps({
            "pack": name, "title": pack["title"], "source": source, "page": pack["page"],
            "licence": pack["licence"], "licence_url": pack["licence_url"],
            "licence_evidence": pack["licence_evidence"], "tags": pack.get("tags", []), "sha256": pack["sha256"],
            "size": pack["size"],
            "fetched": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "files": files}, indent=1) + "\n", encoding="utf-8")
        if final.exists():
            shutil.rmtree(final)
        staged.rename(final)
        log(f"{name}: installed in {final} ({len(files)} files, {pack['licence']})")
        return final
    finally:
        shutil.rmtree(work, ignore_errors=True)


def rebuild_index(base: Path, log=print) -> Path:
    """Rebuild <base>/quaternius/index.json (assets3d_index.py, loaded from this folder: -I keeps it off sys.path)."""
    spec = importlib.util.spec_from_file_location("assets3d_index", HERE / "assets3d_index.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out = module.build_index(base, load_packs())
    log(f"index: {out} ({len(json.loads(out.read_text(encoding='utf-8'))['models'])} models)")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", type=Path, default=None, help="assets folder (default ~/.local/share/carlegid/assets3d)")
    parser.add_argument("--pack", default=None, help="one pack by name (default: all pinned packs)")
    parser.add_argument("--from-file", type=Path, default=None, help="use this archive instead of downloading")
    parser.add_argument("--list", action="store_true", help="list the pinned packs and exit")
    parser.add_argument("--force", action="store_true", help="install again even if already in place")
    parser.add_argument("--index-only", action="store_true", help="only rebuild quaternius/index.json and exit")
    args = parser.parse_args(argv)
    packs = load_packs()
    if args.list:
        for name, pack in packs.items():
            print(f"{name}: {pack['title']} - {pack['licence']} - {pack['size'] / 1e6:.1f} MB - {pack['page']}")
        return 0
    chosen = [args.pack] if args.pack else list(packs)
    unknown = [n for n in chosen if n not in packs]
    if unknown or (args.from_file and len(chosen) != 1):
        parser.error(f"unknown pack {unknown}" if unknown else "--from-file needs exactly one --pack")
    base = args.dir or default_dir()
    status = 0
    try:
        for name in [] if args.index_only else chosen:
            install(name, packs[name], base, args.from_file, args.force)
    except (FetchError, OSError, zipfile.BadZipFile, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        status = 1
    try:
        rebuild_index(base)                                   # the packs in place, whatever failed above
    except (OSError, ValueError) as error:
        print(f"error: index not rebuilt: {error}", file=sys.stderr)
        status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
