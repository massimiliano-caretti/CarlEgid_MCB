"""
Downloads of the Model Hub page (UNS-9): one file at a time, each after the owner's own OK for THAT file.

  prepare(...)   what the consent dialog shows before anything is fetched: the repository, the commit the file is
                 taken from (the one the page read, so the checksum is the file's), the file, its size and checksum,
                 the licence and its class, gated, whether it is a pickle format (it needs a second, explicit OK and
                 is scanned before anything can load it), the destination (the models folder, one folder per model,
                 never replacing a file) and the free disk. It returns a consent token: single use, for that file,
                 that commit and that destination only, valid CONSENT_S seconds.
  start(token)   the owner confirmed: the job joins the queue (one transfer at a time, resumable, checksum-verified:
                 fetch.py); WITHOUT a valid token nothing is fetched. The work is the owner's (net_block.acting_for):
                 the red WEB button cuts it at once.
  stop(job)      ends the transfer between two chunks; the .part stays and the same file resumes later
  snapshot()     every job of this engine run, newest first, with bytes done, speed and state
  changed()      an asyncio.Event set at the next change (the page's Server-Sent Events wait on it: no polling);
                 progress marks a change at most every PROGRESS_S seconds

The owner's Hugging Face token (hub_token.py, UNS-D1, off by default) goes with a file of a gated repository only:
hub_auth(gated) gives the headers (none while it is off, so the request is the same as without it); the job keeps only
whether its repository is gated, never the token, and that flag is not part of what the page or the records see.

A finished file is moved into place, its source recorded (.carlegid_source.json: repository, commit, checksums, for
the remote-code approvals) and scanned at once (security/model_scan): the scan comes back with the job, before
anything loads the file. Every finished, failed or stopped job is appended to <data_dir>/model_hub/downloads.jsonl.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from engine.domains.science.mlresearch.model_hub import fetch, hf_api

CONSENT_S = 15 * 60
PROGRESS_S = 0.5
DISK_MARGIN = 1.05
PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".joblib", ".npy", ".npz")
MAX_JOBS = 200


@dataclass
class Job:
    id: str
    repo: str
    kind: str
    revision: str
    file: str
    size: int
    sha256: str
    blob: str
    destination: str
    folder: str
    user_id: str | None
    licence: str = ""
    state: str = "queued"               # queued | running | checking | done | failed | stopped
    done: int = 0
    speed: float = 0.0                  # bytes per second over the last progress interval
    error: str = ""
    checksum: str = ""
    resumed_from: int = 0
    created: float = field(default_factory=time.time)
    finished: float = 0.0
    scan: dict = field(default_factory=dict)
    gated: bool = False                 # its repository is gated: the owner's token may go with it (hub_token.py)

    def public(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key not in ("user_id", "gated")}


def folder_for(root: Path, repo: str) -> Path:
    """<root>/<name>: one folder per model; <owner>__<name> when <name> is a file or records another repository."""
    from engine.security.model_scan.remote_code import source_of

    name = repo.rsplit("/", 1)[-1]
    plain = root / name
    if not plain.exists() or (plain.is_dir() and source_of(plain).get("repo") in (None, repo)):
        return plain
    return root / repo.replace("/", "__")


class Downloads:
    def __init__(self, records: Path | None = None):
        self._records = records
        self._consents: dict[str, dict] = {}
        self._jobs: dict[str, Job] = {}
        self._stops: dict[str, asyncio.Event] = {}
        self._queue: list[str] = []
        self._worker: asyncio.Task | None = None
        self._changed = asyncio.Event()
        self._marked = 0.0
        self.hub_auth = None            # gated -> the token's headers (the route sets it; None = never a token)

    # ------------------------------------------------------------------ the consent
    def prepare(self, info: dict, name: str, root: Path) -> dict:
        from engine.domains.science.mlresearch.licences import classify

        row = next((f for f in info.get("files") or [] if f.get("name") == name), None)
        if row is None:
            raise hf_api.HubError(f"{name} is not a file of {info.get('repo')}", 404)
        folder = folder_for(root, info["repo"])
        target = folder / name
        free = shutil.disk_usage(_existing_parent(folder)).free
        part = target.with_name(target.name + ".part")
        resumable = part.stat().st_size if part.is_file() else 0
        consent = {"token": secrets.token_urlsafe(24), "expires": time.time() + CONSENT_S, "repo": info["repo"],
                   "kind": info.get("kind", "model"), "revision": info.get("sha") or "main", "file": name,
                   "size": int(row.get("size") or 0), "sha256": row.get("sha256") or "", "blob": row.get("blob") or "",
                   "licence": info.get("licence") or "", "licence_check": classify(str(info.get("licence") or "")),
                   "gated": info.get("gated") or False, "destination": str(target), "folder": str(folder),
                   "exists": target.exists(), "resumable_bytes": resumable, "disk_free": free,
                   "disk_ok": free >= (int(row.get("size") or 0) - resumable) * DISK_MARGIN,
                   "pickle": name.lower().endswith(PICKLE_SUFFIXES),
                   "checksum": "sha256" if row.get("sha256") else "git blob sha1" if row.get("blob") else ""}
        self._consents = {token: item for token, item in self._consents.items() if item["expires"] > time.time()}
        self._consents[consent["token"]] = consent
        return {key: value for key, value in consent.items() if key != "expires"}

    def start(self, token: str, user_id: str | None, allow_pickle: bool = False) -> Job:
        consent = self._consents.pop(str(token or ""), None)
        if consent is None or consent["expires"] < time.time():
            raise PermissionError("no valid consent for this download: open the file's consent dialog again")
        if consent["pickle"] and not allow_pickle:
            self._consents[consent["token"]] = consent                # the same dialog can still say yes
            raise PermissionError("a pickle-format file needs its own explicit OK (it can run code when loaded)")
        if not consent["disk_ok"]:
            raise OSError("not enough free disk space for this file")
        job = Job(id=secrets.token_hex(6), repo=consent["repo"], kind=consent["kind"], revision=consent["revision"],
                  file=consent["file"], size=consent["size"], sha256=consent["sha256"], blob=consent["blob"],
                  destination=consent["destination"], folder=consent["folder"], user_id=user_id, licence=consent["licence"],
                  gated=bool(consent.get("gated")))
        self._jobs[job.id] = job
        self._stops[job.id] = asyncio.Event()
        self._queue.append(job.id)
        while len(self._jobs) > MAX_JOBS:
            oldest = next(iter(self._jobs))
            if self._jobs[oldest].state in ("queued", "running", "checking"):
                break
            self._jobs.pop(oldest)
            self._stops.pop(oldest, None)
        self._mark(force=True)
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._work())
        return job

    def stop(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.state not in ("queued", "running", "checking"):
            return False
        self._stops[job_id].set()
        if job.state == "queued":
            self._queue.remove(job_id)
            self._finish(job, "stopped")
        return True

    # ------------------------------------------------------------------ the state
    def snapshot(self) -> dict:
        jobs = sorted(self._jobs.values(), key=lambda job: -job.created)
        return {"jobs": [job.public() for job in jobs], "running": any(j.state in ("running", "checking") for j in jobs),
                "queued": len(self._queue)}

    def changed(self) -> asyncio.Event:
        return self._changed

    def _mark(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._marked >= PROGRESS_S:
            self._marked = now
            event, self._changed = self._changed, asyncio.Event()
            event.set()

    # ------------------------------------------------------------------ the work
    async def _work(self) -> None:
        while self._queue:
            job = self._jobs[self._queue.pop(0)]
            await self._one(job)

    async def _one(self, job: Job) -> None:
        from engine.core.platform import net_block

        if net_block.blocked_for(job.user_id):
            self._finish(job, "failed", "the Internet is blocked by the WEB button: press it again to download")
            return
        target = Path(job.destination)
        part = target.with_name(target.name + ".part")
        job.state = "running"
        self._mark(force=True)
        last = [time.monotonic(), 0]

        def progress(done: int, total: int) -> None:
            job.done = done
            now = time.monotonic()
            if now - last[0] >= PROGRESS_S:
                job.speed = (done - last[1]) / (now - last[0])
                last[0], last[1] = now, done
                self._mark()

        auth = self.hub_auth(job.gated) if self.hub_auth is not None else {}
        try:
            with net_block.acting_for(job.user_id):
                result = await fetch.fetch(hf_api.file_url(job.repo, job.file, job.revision, job.kind), part,
                                           size=job.size, sha256=job.sha256, blob=job.blob, revision=job.revision,
                                           progress=progress, stop=self._stops[job.id], **({"headers": auth} if auth else {}))
        except fetch.FetchStopped:
            self._finish(job, "stopped", "stopped: the part already fetched stays and resumes")
            return
        except (fetch.FetchFailed, hf_api.HubError, OSError) as exc:
            self._finish(job, "failed", str(exc))
            return
        except Exception as exc:                                        # httpx errors: the network, the server
            self._finish(job, "failed", f"{type(exc).__name__}: {exc}"[:300])
            return
        job.state, job.done, job.checksum, job.resumed_from = "checking", job.size, result["checksum"], \
            result["resumed_from"]
        self._mark(force=True)
        try:
            await asyncio.to_thread(self._place, job, part, target)
        except OSError as exc:
            self._finish(job, "failed", f"not moved into place: {exc}")
            return
        self._finish(job, "done")

    def _place(self, job: Job, part: Path, target: Path) -> None:
        from engine.security.model_scan import file_scan, remote_code
        from engine.storage.output_names import free_sibling

        final = free_sibling(target)                                 # an existing file is never replaced
        part.replace(final)
        fetch.sidecar(part).unlink(missing_ok=True)
        job.destination = str(final)
        folder = Path(job.folder)
        remote_code.write_source(folder, job.repo, job.revision,
                                 {str(final.relative_to(folder)): job.sha256 or job.blob})
        job.scan = file_scan.scan_file(final)

    def _finish(self, job: Job, state: str, error: str = "") -> None:
        job.state, job.error, job.finished = state, error, time.time()
        self._mark(force=True)
        if self._records is None:
            return
        try:
            self._records.parent.mkdir(parents=True, exist_ok=True)
            with self._records.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({**job.public(), "scan": job.scan.get("verdict", "")}, sort_keys=True) + "\n")
        except OSError:
            pass


def _existing_parent(folder: Path) -> Path:
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return folder


_downloads: Downloads | None = None


def downloads(records: Path | None = None) -> Downloads:
    """The engine's one download queue (made at the first use)."""
    global _downloads
    if _downloads is None:
        _downloads = Downloads(records)
    return _downloads


def reset(records: Path | None = None) -> Downloads:
    global _downloads
    _downloads = Downloads(records)
    return _downloads
