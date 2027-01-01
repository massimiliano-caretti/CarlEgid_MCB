"""
Bounded downloads: a body is never read past its byte limit, so an endless or huge answer cannot exhaust the memory
or the disk.

  read_limited(response, cap)        the body of a streamed httpx response; DownloadTooLarge past `cap` bytes,
                                     refused at once when the Content-Length already says so (uncompressed bodies)
  read_limited_sync(response, cap)   the same for a synchronous client
  read_truncated(response, cap)      (at most `cap` bytes, truncated?): the rest is never downloaded
  download_to_file(client, url, target, max_bytes=...)  streams into a temporary file next to the target (the
                                     same Content-Length precheck + counted stream), validates it if asked, then
                                     moves it in place: an interrupted, refused or too large download never leaves a
                                     half file and never looks complete
  download_file(url, target, ...)    the same with its own client: timeout, redirects, and optionally pinned to
                                     the checked address (pinned_http.PinnedTransport: DNS-rebinding safe)
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, Container

if TYPE_CHECKING:
    import httpx

    from engine.core.platform.pinned_http import Check

STREAM_CHUNK = 1 << 16


class DownloadTooLarge(ValueError):
    """The body is larger than the limit (the declared size, or what was read before stopping)."""

    def __init__(self, limit: int, size: int | None = None) -> None:
        super().__init__(f"larger than {limit} bytes")
        self.limit, self.size = limit, size


class DownloadStatusError(Exception):
    """The server answered with a status the caller does not accept."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


def declared_size(response: "httpx.Response") -> int | None:
    """The Content-Length of an uncompressed body (what the stream will yield), else None."""
    if (response.headers.get("content-encoding") or "identity").strip().lower() != "identity":
        return None                          # the length of the compressed bytes, not of the decoded body
    try:
        size = int(response.headers.get("content-length") or "")
    except ValueError:
        return None
    return size if size >= 0 else None


def _precheck(response: "httpx.Response", cap: int) -> None:
    declared = declared_size(response)
    if declared is not None and declared > cap:
        raise DownloadTooLarge(cap, declared)


async def read_limited(response: "httpx.Response", cap: int, chunk_size: int | None = None) -> bytes:
    _precheck(response, cap)
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size):
        body += chunk
        if len(body) > cap:
            raise DownloadTooLarge(cap, len(body))
    return bytes(body)


def read_limited_sync(response: "httpx.Response", cap: int, chunk_size: int | None = None) -> bytes:
    _precheck(response, cap)
    body = bytearray()
    for chunk in response.iter_bytes(chunk_size):
        body += chunk
        if len(body) > cap:
            raise DownloadTooLarge(cap, len(body))
    return bytes(body)


async def read_truncated(response: "httpx.Response", cap: int, chunk_size: int = STREAM_CHUNK) -> tuple[bytes, bool]:
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size):
        room = cap - len(body)
        if len(chunk) > room:
            body += chunk[:room]
            return bytes(body), True
        body += chunk
    return bytes(body), False


async def download_to_file(client: "httpx.AsyncClient", url: str, target: Path | Callable[[], Path], *,
                           max_bytes: int, partial: Path | None = None, method: str = "GET",
                           ok_status: Container[int] | None = None, validate: Callable[[Path], None] | None = None,
                           chunk_size: int | None = STREAM_CHUNK, **request) -> tuple[Path, int]:
    """
    Streams `url` into `partial` (default: ".<name>.part" next to the target) and moves it to the target; returns
    (the final path, the size). target may be a function called at the end (a name still free at that moment).
    ok_status: the accepted statuses (DownloadStatusError otherwise); by default response.raise_for_status().
    validate(partial) may raise to refuse the content. On any failure the temporary file is removed.
    """
    if partial is None:
        if callable(target):
            raise ValueError("a target chosen at the end needs an explicit partial path")
        partial = target.with_name(f".{target.name}.part")
    size = 0
    try:
        async with client.stream(method, url, **request) as response:
            if ok_status is None:
                response.raise_for_status()
            elif response.status_code not in ok_status:
                raise DownloadStatusError(response.status_code)
            _precheck(response, max_bytes)
            partial.parent.mkdir(parents=True, exist_ok=True)
            with partial.open("wb") as handle:
                async for chunk in response.aiter_bytes(chunk_size):
                    size += len(chunk)
                    if size > max_bytes:
                        raise DownloadTooLarge(max_bytes, size)
                    handle.write(chunk)
        if validate is not None:
            validate(partial)
        final = target() if callable(target) else target
        partial.replace(final)
        return final, size
    finally:
        partial.unlink(missing_ok=True)       # interrupted, refused or too large: no half file is left


async def download_file(url: str, target: Path, *, max_bytes: int, timeout: float = 60, check: "Check | None" = None,
                        headers: dict[str, str] | None = None, follow_redirects: bool = False,
                        **options) -> tuple[Path, int]:
    """download_to_file with its own client; check: pin every request to the address it returns (pinned_http)."""
    import httpx

    from engine.core.platform.pinned_http import pinned_client

    settings = {"timeout": timeout, "headers": headers, "follow_redirects": follow_redirects}
    client = pinned_client(check, **settings) if check is not None else httpx.AsyncClient(**settings)
    async with client:
        return await download_to_file(client, url, target, max_bytes=max_bytes, **options)
