"""
Fetch the Poly Haven library (CC0) for the 3D scenes (docs/SCENE3D.md), once, outside the repository.

    python scripts/install/fetch_polyhaven.py [--types models,hdris,textures] [--res 1k] [--only ID[,ID]]
                                              [--with-arm] [--list] [--limit N] [--dir DIR]

  - everything comes from Poly Haven's public API (https://api.polyhaven.com, docs:
    https://github.com/Poly-Haven/Public-API) and its download host; only https://api.polyhaven.com and
    https://dl.polyhaven.org are contacted, and a redirect anywhere else is refused;
  - models: the glTF at the chosen resolution and its "include" files (.bin, textures) into
    polyhaven/models/<id>/, keeping their relative paths (no "..", no absolute path, no backslash);
    HDRIs: the .hdr into polyhaven/hdris/<id>.hdr; textures: the jpg maps among Diffuse, nor_gl, Rough, AO,
    Displacement, Metal into polyhaven/textures/<id>/ (the packed "arm" map repeats AO, Rough and Metal, so it is
    left out unless --with-arm is given);
  - an asset that Poly Haven does not publish at the chosen resolution (e.g. a model with no glTF) is reported as
    unavailable and skipped: it is not a failure;
  - every file is checked against the size and MD5 that Poly Haven publishes in /files/<id>: a file is written to
    <name>.part and moved into place in one rename only when both match; a mismatch deletes it and fails that asset
    (the others go on); files already in place that match are not downloaded again, so a run can be repeated;
  - polite: a descriptive User-Agent, at most 4 downloads at once, retries with backoff on network errors;
  - polyhaven/index.json (written atomically after each type and at the end) lists only the fully verified assets,
    with licence, name, categories, tags, authors, size in metres (models), relative paths and MD5s.
    Default dir: ~/.local/share/carlegid/assets3d (polyhaven_<res>/ for a resolution other than 1k).

Standard library only; the engine is not imported.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api.polyhaven.com"
HOSTS = frozenset({"api.polyhaven.com", "dl.polyhaven.org"})
USER_AGENT = "CarlEgid-asset-fetch/1.0 (CC0 library download; standard-library Python)"
CHUNK = 1024 * 1024
TIMEOUT_S = 60
MAX_JSON = 64 * 1024 * 1024
MAX_JOBS = 4
TYPES = ("models", "hdris", "textures")
KIND = {"models": "model", "hdris": "hdri", "textures": "texture"}
RESOLUTIONS = ("1k", "2k")
# Texture maps kept, in Poly Haven's /files names, with their key in the index
TEXTURE_MAPS = {"Diffuse": "diffuse", "nor_gl": "normal", "Rough": "rough", "AO": "ao",
                "Displacement": "displacement", "Metal": "metal"}
ARM_MAP = {"arm": "arm"}             # AO + Rough + Metal packed in one image: only with --with-arm
LICENCE = "CC0 1.0 Universal"
LICENCE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
ASSET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class FetchError(RuntimeError):
    """An asset (or the API) could not be fetched or did not match what Poly Haven publishes."""


class Unavailable(FetchError):
    """Poly Haven publishes no file of this kind at the chosen resolution: skipped, not a failure."""


class Transient(FetchError):
    """A network hiccup worth another try (connection, timeout, 5xx/429, a short read)."""


def default_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "carlegid" / "assets3d"


def library_dir(base: Path, res: str) -> Path:
    return base / ("polyhaven" if res == "1k" else f"polyhaven_{res}")


def safe_name(name: str) -> bool:
    """A relative path inside the target: no absolute path, no drive, no "..", no backslash tricks."""
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def md5_of(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def matches(path: Path, size: int, md5: str) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_size == size and md5_of(path) == md5


class Client:
    """The API and download client: allowed hosts only (redirects included), retries with backoff."""

    def __init__(self, api: str = API, hosts=HOSTS, schemes=("https",), retries: int = 4, backoff: float = 2.0):
        self.api, self.hosts, self.schemes = api.rstrip("/"), frozenset(hosts), tuple(schemes)
        self.retries, self.backoff = max(1, retries), backoff
        client = self

        class Redirects(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if not client.allowed(newurl):
                    raise FetchError(f"redirect to a host that is not Poly Haven's refused: {newurl[:100]!r}")
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        self.opener = urllib.request.build_opener(Redirects())

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        return (parts.scheme in self.schemes and (parts.hostname or "") in self.hosts
                and parts.username is None and parts.password is None)

    def _open(self, url: str):
        if not self.allowed(url):
            raise FetchError(f"not a Poly Haven address, refused: {url[:100]!r}")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            return self.opener.open(request, timeout=TIMEOUT_S)
        except urllib.error.HTTPError as error:
            if error.code >= 500 or error.code == 429:
                raise Transient(f"HTTP {error.code} from {url[:100]}") from error
            raise FetchError(f"HTTP {error.code} from {url[:100]}") from error
        except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException) as error:
            raise Transient(f"{type(error).__name__}: {error} ({url[:100]})") from error

    def _retry(self, action):
        for attempt in range(self.retries):
            try:
                return action()
            except Transient:
                if attempt + 1 == self.retries:
                    raise
                time.sleep(self.backoff * (2 ** attempt))
        raise AssertionError("unreachable")

    def json(self, path: str):
        def once():
            with self._open(f"{self.api}{path}") as response:
                try:
                    data = response.read(MAX_JSON + 1)
                except (ConnectionError, TimeoutError, http.client.HTTPException) as error:
                    raise Transient(f"{type(error).__name__} reading {path}") from error
            if len(data) > MAX_JSON:
                raise FetchError(f"the answer to {path} is too large")
            return json.loads(data.decode("utf-8"))
        return self._retry(once)

    def download(self, url: str, target: Path, size: int, md5: str) -> int:
        """Stream url into target.part, check size and MD5, rename onto target; returns the bytes written."""
        part = target.with_name(target.name + ".part")

        def once():
            target.parent.mkdir(parents=True, exist_ok=True)
            digest, written = hashlib.md5(usedforsecurity=False), 0
            try:
                with self._open(url) as response, part.open("wb") as out:
                    declared = response.headers.get("Content-Length")
                    if declared is not None and declared.isdigit() and int(declared) != size:
                        raise FetchError(f"{target.name}: the server sends {declared} bytes, Poly Haven says {size}")
                    for block in iter(lambda: response.read(CHUNK), b""):
                        written += len(block)
                        if written > size:
                            raise FetchError(f"{target.name}: larger than the {size} bytes Poly Haven publishes")
                        digest.update(block)
                        out.write(block)
                if written != size:
                    raise Transient(f"{target.name}: {written} of {size} bytes received")
                if digest.hexdigest() != md5:
                    raise FetchError(f"{target.name}: MD5 {digest.hexdigest()} is not the published {md5}")
            except (ConnectionError, TimeoutError, http.client.HTTPException) as error:
                part.unlink(missing_ok=True)
                raise Transient(f"{target.name}: {type(error).__name__} while reading") from error
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            os.replace(part, target)
            return written
        return self._retry(once)


def _entry(rel: str, spec: dict) -> dict:
    if not isinstance(spec, dict) or not isinstance(spec.get("url"), str):
        raise FetchError(f"{rel}: no download address in /files")
    md5, size = spec.get("md5"), spec.get("size")
    if not isinstance(md5, str) or not re.fullmatch(r"[0-9a-f]{32}", md5) or not isinstance(size, int) or size < 0:
        raise FetchError(f"{rel}: /files gives no valid size and MD5")
    return {"rel": rel, "url": spec["url"], "size": size, "md5": md5}


def plan_files(kind: str, asset_id: str, files: dict, res: str, with_arm: bool = False) -> tuple[list[dict], dict]:
    """The files to fetch for one asset ([{rel, url, size, md5}], rel relative to the library folder) and the
    index "files" map. Raises FetchError when the resolution is missing or a path is unsafe."""
    if not ASSET_ID.match(asset_id) or not safe_name(asset_id):
        raise FetchError(f"unsafe asset id {asset_id!r}")
    if kind == "models":
        gltf = (((files.get("gltf") or {}).get(res) or {}).get("gltf")) or None
        if not gltf:
            raise Unavailable(f"no {res} glTF published")
        main = urllib.parse.unquote(urllib.parse.urlsplit(gltf.get("url", "")).path.rsplit("/", 1)[-1])
        if not safe_name(main) or "/" in main or not main.endswith(".gltf"):
            raise FetchError(f"unsafe glTF name {main!r}")
        plan = [_entry(f"models/{asset_id}/{main}", gltf)]
        for name, spec in sorted((gltf.get("include") or {}).items()):
            if not isinstance(name, str) or not safe_name(name):
                raise FetchError(f"unsafe include path {name!r}: refused")
            plan.append(_entry(f"models/{asset_id}/{name}", spec))
        if len({p["rel"] for p in plan}) != len(plan):
            raise FetchError("two files of the model share one path")
        return plan, {"gltf": plan[0]["rel"]}
    if kind == "hdris":
        hdr = (((files.get("hdri") or {}).get(res) or {}).get("hdr")) or None
        if not hdr:
            raise Unavailable(f"no {res} .hdr published")
        rel = f"hdris/{asset_id}.hdr"
        return [_entry(rel, hdr)], {"hdr": rel}
    plan, index = [], {}
    for source, key in {**TEXTURE_MAPS, **(ARM_MAP if with_arm else {})}.items():
        jpg = (((files.get(source) or {}).get(res) or {}).get("jpg")) or None
        if not jpg:
            continue
        name = urllib.parse.unquote(urllib.parse.urlsplit(jpg.get("url", "")).path.rsplit("/", 1)[-1])
        if not safe_name(name) or "/" in name or not name.lower().endswith(".jpg"):
            raise FetchError(f"unsafe texture name {name!r}")
        rel = f"textures/{asset_id}/{name}"
        plan.append(_entry(rel, jpg))
        index[key] = rel
    if not plan:
        raise Unavailable(f"no {res} jpg map published")
    return plan, index


def describe(kind: str, info: dict) -> dict:
    """The index fields taken from the asset list (the same data /info/<id> returns)."""
    authors = info.get("authors") or {}
    entry = {"type": KIND[kind], "name": str(info.get("name", "")),
             "categories": [str(c) for c in info.get("categories") or []],
             "tags": [str(t) for t in info.get("tags") or []],
             "authors": sorted(str(a) for a in (authors if isinstance(authors, (dict, list)) else []))}
    dims = info.get("dimensions")
    if kind == "models" and isinstance(dims, list) and len(dims) == 3 and all(isinstance(d, (int, float)) for d in dims):
        entry["dimensions_m"] = [round(float(d) / 1000.0, 4) for d in dims]
    return entry


def fetch_asset(client: Client, root: Path, kind: str, asset_id: str, info: dict, res: str,
                with_arm: bool = False) -> dict:
    """Download (or find in place) one asset; returns {"status": done|skipped|unavailable|failed, "bytes",
    "entry"|"error"}."""
    try:
        files = client.json(f"/files/{urllib.parse.quote(asset_id, safe='')}")
        if not isinstance(files, dict):
            raise FetchError("/files did not answer with an object")
        plan, index_files = plan_files(kind, asset_id, files, res, with_arm)
        fetched = 0
        for item in plan:
            target = root / item["rel"]
            if not client.allowed(item["url"]):
                raise FetchError(f"{item['rel']}: not a Poly Haven address, refused: {item['url'][:100]!r}")
            if matches(target, item["size"], item["md5"]):
                continue
            target.unlink(missing_ok=True)
            fetched += client.download(item["url"], target, item["size"], item["md5"])
        entry = describe(kind, info)
        entry["files"] = index_files
        entry["md5"] = {item["rel"]: item["md5"] for item in plan}
        entry["bytes"] = sum(item["size"] for item in plan)
        return {"status": "done" if fetched else "skipped", "bytes": fetched, "entry": entry}
    except Unavailable as error:
        return {"status": "unavailable", "bytes": 0, "error": str(error)}
    except (FetchError, OSError, ValueError) as error:
        return {"status": "failed", "bytes": 0, "error": str(error)}


def load_index(root: Path, res: str) -> dict:
    try:
        data = json.loads((root / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("source") != "polyhaven" or data.get("resolution") != res:
        return {}
    assets = data.get("assets")
    return assets if isinstance(assets, dict) else {}


def write_index(root: Path, res: str, assets: dict) -> Path:
    """index.json in one rename (a reader sees the old or the new file, never half of one)."""
    root.mkdir(parents=True, exist_ok=True)
    body = {"source": "polyhaven", "licence": LICENCE, "licence_url": LICENCE_URL, "resolution": res,
            "fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "assets": {k: assets[k] for k in sorted(assets)}}
    handle, temp = tempfile.mkstemp(prefix=".index-", suffix=".json", dir=root)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(body, out, indent=1, ensure_ascii=False)
            out.write("\n")
        os.replace(temp, root / "index.json")
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return root / "index.json"


def select(listing: dict, only: set[str] | None, limit: int | None) -> list[str]:
    ids = sorted(k for k in listing if isinstance(k, str) and isinstance(listing[k], dict))
    if only is not None:
        ids = [i for i in ids if i in only]
    return ids[:limit] if limit is not None else ids


def estimate(client: Client, kind: str, ids: list[str], res: str, jobs: int, with_arm: bool = False) -> dict:
    """{"assets", "bytes", "unavailable": [ids], "errors": {id: reason}} from /files, without downloading anything."""
    def one(asset_id):
        try:
            files = client.json(f"/files/{urllib.parse.quote(asset_id, safe='')}")
            if not isinstance(files, dict):
                raise FetchError("/files did not answer with an object")
            plan, _ = plan_files(kind, asset_id, files, res, with_arm)
            return asset_id, sum(p["size"] for p in plan), None
        except Unavailable:
            return asset_id, None, None
        except (FetchError, ValueError) as error:
            return asset_id, None, str(error)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        sizes = list(pool.map(one, ids))
    return {"assets": sum(1 for _, s, _ in sizes if s is not None), "bytes": sum(s for _, s, _ in sizes if s),
            "unavailable": [i for i, s, e in sizes if s is None and e is None],
            "errors": {i: e for i, _, e in sizes if e is not None}}


def run(base: Path, types: list[str], res: str = "1k", only: set[str] | None = None, limit: int | None = None,
        list_only: bool = False, client: Client | None = None, jobs: int = MAX_JOBS, with_arm: bool = False,
        log=print) -> dict:
    client = client or Client()
    jobs = max(1, min(int(jobs), MAX_JOBS))
    root = library_dir(base, res)
    started = time.monotonic()
    summary = {"done": 0, "skipped": 0, "unavailable": {}, "failed": {}, "bytes": 0, "per_type": {}, "index": None}
    assets = {} if list_only else load_index(root, res)
    lock = threading.Lock()
    try:
        for kind in types:
            listing = client.json(f"/assets?t={kind}")
            if not isinstance(listing, dict):
                raise FetchError(f"/assets?t={kind} did not answer with an object")
            ids = select(listing, only, limit)
            if list_only:
                found = estimate(client, kind, ids, res, jobs, with_arm)
                summary["per_type"][kind] = found
                summary["bytes"] += found["bytes"]
                summary["unavailable"].update({i: f"no {res} files" for i in found["unavailable"]})
                summary["failed"].update(found["errors"])
                missing, errors = found["unavailable"], found["errors"]
                log(f"{kind}: {found['assets']} assets at {res}, {found['bytes'] / 1e9:.2f} GB"
                    + (f"; {len(missing)} unavailable at {res}: {', '.join(missing[:10])}" if missing else "")
                    + (f"; {len(errors)} unreadable: {', '.join(sorted(errors)[:10])}" if errors else ""))
                continue
            stats = {"done": 0, "skipped": 0, "unavailable": 0, "failed": 0, "bytes": 0}
            counter = [0]

            def work(asset_id, kind=kind, ids=ids, listing=listing, stats=stats, counter=counter):
                result = fetch_asset(client, root, kind, asset_id, listing[asset_id], res, with_arm)
                with lock:
                    counter[0] += 1
                    stats[result["status"]] += 1
                    stats["bytes"] += result["bytes"]
                    if result["status"] == "failed":
                        assets.pop(asset_id, None)
                        summary["failed"][asset_id] = result["error"]
                        detail = f"FAILED: {result['error']}"
                    elif result["status"] == "unavailable":
                        assets.pop(asset_id, None)
                        summary["unavailable"][asset_id] = result["error"]
                        detail = f"unavailable, skipped: {result['error']}"
                    else:
                        assets[asset_id] = result["entry"]
                        detail = (f"{result['status']} ({len(result['entry']['md5'])} files, "
                                  f"{result['bytes'] / 1e6:.1f} MB fetched)")
                    log(f"[{kind} {counter[0]}/{len(ids)}] {asset_id}: {detail}")

            with ThreadPoolExecutor(max_workers=jobs) as pool:
                list(pool.map(work, ids))
            summary["per_type"][kind] = stats
            for key in ("done", "skipped", "bytes"):
                summary[key] += stats[key]
            summary["index"] = str(write_index(root, res, assets))
            log(f"{kind}: {stats['done']} done, {stats['skipped']} already in place, "
                f"{stats['unavailable']} unavailable, {stats['failed']} failed, "
                f"{stats['bytes'] / 1e9:.2f} GB fetched")
    finally:
        if not list_only and (assets or summary["index"]):
            summary["index"] = str(write_index(root, res, assets))
    summary["seconds"] = round(time.monotonic() - started, 1)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", type=Path, default=None, help="assets folder (default ~/.local/share/carlegid/assets3d)")
    parser.add_argument("--types", default=",".join(TYPES), help="models,hdris,textures (default: all)")
    parser.add_argument("--res", default="1k", choices=RESOLUTIONS, help="resolution (default 1k)")
    parser.add_argument("--only", default=None, help="only these asset ids, comma-separated")
    parser.add_argument("--with-arm", action="store_true", help="textures: also the packed arm map (AO+Rough+Metal)")
    parser.add_argument("--list", action="store_true", help="count and estimated size only, nothing downloaded")
    parser.add_argument("--limit", type=int, default=None, help="at most N assets per type (tests)")
    parser.add_argument("--jobs", type=int, default=MAX_JOBS, help=f"parallel downloads (at most {MAX_JOBS})")
    args = parser.parse_args(argv)
    types = [t.strip() for t in args.types.split(",") if t.strip()]
    if not types or any(t not in TYPES for t in types):
        parser.error(f"--types takes a comma-separated list of {', '.join(TYPES)}")
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be 0 or more")
    only = {i.strip() for i in args.only.split(",") if i.strip()} if args.only else None
    base = args.dir or default_dir()
    try:
        summary = run(base, types, args.res, only, args.limit, args.list, jobs=args.jobs, with_arm=args.with_arm,
                      log=lambda line: print(line, flush=True))
    except (FetchError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if args.list:
        print(f"total: {summary['bytes'] / 1e9:.2f} GB at {args.res} into {library_dir(base, args.res)}"
              + (" (with arm maps)" if args.with_arm else ""))
        return 0
    failed = summary["failed"]
    print(f"summary: {summary['done']} downloaded, {summary['skipped']} already in place, "
          f"{len(summary['unavailable'])} unavailable, {len(failed)} failed, "
          f"{summary['bytes'] / 1e9:.2f} GB fetched in {summary['seconds']:.0f} s; index: {summary['index']}")
    for asset_id, reason in sorted(summary["unavailable"].items()):
        print(f"  unavailable {asset_id}: {reason}")
    for asset_id, error in sorted(failed.items()):
        print(f"  failed {asset_id}: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
