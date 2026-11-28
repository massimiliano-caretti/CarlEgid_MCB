"""
One file from the Hub into a ".part" file next to its destination, resumable and checked (UNS-9):

  - an existing .part of the same file (its sidecar names the same commit and checksum) is resumed with an HTTP
    Range request from its length; the bytes already there are hashed first; a server that ignores the Range
    starts the file again (a 200 answer), one that says the range is past the end (416) means it is all there;
  - the bytes are hashed while they are written: the sha256 the Hub lists for an LFS file, or the git blob id
    (sha1 of "blob <size>\\0" + content) of a small file; the size must match too;
  - `stop` (an asyncio.Event) ends the transfer between two chunks: the .part and its sidecar stay for a resume;
  - a file whose checksum does not match is never moved into place: it is renamed <name>.mismatch (kept, not deleted)
    and the fetch fails.

progress(done, total) is called after every chunk (the caller throttles what it shows). headers: extra request
headers, only the owner's token of a gated file (hub_token.gated_headers); none = the request exactly as before.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Callable

from engine.domains.science.mlresearch.model_hub import hf_api
from engine.storage.output_names import free_sibling

HASH_BLOCK = 8 << 20


class FetchStopped(Exception):
    """The owner stopped the transfer: the .part stays and resumes later."""


class FetchFailed(Exception):
    """The transfer or its check failed (the message says which)."""


def sidecar(part: Path) -> Path:
    return part.with_name(part.name + ".json")


def _hasher(sha256: str, blob: str, size: int):
    if sha256:
        return hashlib.sha256(), sha256.lower(), "sha256"
    if blob:
        digest = hashlib.sha1(usedforsecurity=False)
        digest.update(f"blob {size}\0".encode())
        return digest, blob.lower(), "git blob sha1"
    return None, "", ""


def _resumable(part: Path, identity: dict) -> int:
    """The length to resume from: 0 unless the .part belongs to this same file (commit and checksum)."""
    try:
        known = json.loads(sidecar(part).read_text(encoding="utf-8"))
        return part.stat().st_size if known == identity else 0
    except (OSError, ValueError):
        return 0


def _hash_existing(part: Path, digest, length: int) -> None:
    with part.open("rb") as handle:
        left = length
        while left > 0:
            block = handle.read(min(HASH_BLOCK, left))
            if not block:
                break
            digest.update(block)
            left -= len(block)


async def fetch(url: str, part: Path, *, size: int, sha256: str = "", blob: str = "", revision: str = "",
                progress: Callable[[int, int], None] | None = None, stop: asyncio.Event | None = None,
                headers: dict[str, str] | None = None) -> dict:
    """{"bytes", "checksum": "sha256" | "git blob sha1" | "", "resumed_from"} once the .part is whole and checked."""
    part.parent.mkdir(parents=True, exist_ok=True)
    identity = {"url": url, "revision": revision, "size": size, "sha256": sha256, "blob": blob}
    start = _resumable(part, identity)
    if start > size:
        start = 0
    digest, expected, method = _hasher(sha256, blob, size)
    if start and digest is not None:
        await asyncio.to_thread(_hash_existing, part, digest, start)
    sidecar(part).write_text(json.dumps(identity, sort_keys=True), encoding="utf-8")
    done = start
    if start < size or size == 0:
        sent = {**(headers or {}), **({"Range": f"bytes={start}-"} if start else {})}
        async with hf_api.client(hf_api.STREAM) as http, http.stream("GET", url, headers=sent) as response:
            if response.status_code == 416 and start:
                pass                                                     # everything is already there
            elif response.status_code >= 400:
                raise FetchFailed(str(hf_api.failure(response, part.name[:-5])))
            else:
                if start and response.status_code != 206:                # the Range was ignored: from the start
                    start = done = 0
                    digest, expected, method = _hasher(sha256, blob, size)
                with part.open("ab" if start else "wb") as handle:
                    async for chunk in response.aiter_bytes():              # as received: a cut loses nothing
                        if stop is not None and stop.is_set():
                            raise FetchStopped(part.name)
                        handle.write(chunk)
                        if digest is not None:
                            digest.update(chunk)
                        done += len(chunk)
                        if done > size > 0:
                            raise FetchFailed(f"{part.name[:-5]}: more bytes than the {size} the Hub listed")
                        if progress:
                            progress(done, size)
    if size and done != size:
        raise FetchFailed(f"{part.name[:-5]}: {done} of {size} bytes received")
    if digest is not None and digest.hexdigest() != expected:
        bad = free_sibling(part.with_name(part.name[:-5] + ".mismatch"))
        part.replace(bad)
        sidecar(part).unlink(missing_ok=True)
        raise FetchFailed(f"{part.name[:-5]}: the {method} does not match the Hub's (kept as {bad.name}, not used)")
    return {"bytes": done, "checksum": method, "resumed_from": start}
