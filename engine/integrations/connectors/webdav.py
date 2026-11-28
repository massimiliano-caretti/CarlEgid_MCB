"""
WebDAV folder listings (Nextcloud files, RFC 4918 PROPFIND with Depth: 1) for the native connectors.

The request goes through the connector's RestRunner (the same address checks, credential and size limit); the
multistatus answer is parsed with the safe XML reader of the formats (no entity declarations,
engine/formats/common/safety.safe_xml) into one entry per item: its path relative to the listed folder, a folder or
not, size, type and modification time.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlsplit

from engine.formats.common.safety import safe_xml
from engine.integrations.connectors.rest import RestRunner
from engine.integrations.connectors.spec import ConnectorError, Operation

DAV = "{DAV:}"
PROPFIND_BODY = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:displayname/><d:getcontentlength/>'
                 '<d:getcontenttype/><d:getlastmodified/><d:resourcetype/></d:prop></d:propfind>')
MAX_ENTRIES = 500


def parse_multistatus(raw: bytes, listed_path: str) -> list[dict[str, Any]]:
    """The entries of a PROPFIND answer, without the listed folder itself."""
    try:
        root = safe_xml(raw)
    except Exception as exc:
        raise ConnectorError(f"WebDAV: unreadable answer ({type(exc).__name__})") from None
    base = unquote(listed_path).rstrip("/")
    entries = []
    for response in root.iter(f"{DAV}response"):
        href = unquote(urlsplit(response.findtext(f"{DAV}href") or "").path)
        if href.rstrip("/") == base:
            continue
        prop = response.find(f"{DAV}propstat/{DAV}prop")
        if prop is None:
            continue
        folder = prop.find(f"{DAV}resourcetype/{DAV}collection") is not None
        size = prop.findtext(f"{DAV}getcontentlength")
        entries.append({"name": href.rstrip("/").rsplit("/", 1)[-1], "folder": folder,
                        "size": int(size) if size and size.isdigit() else None,
                        "type": prop.findtext(f"{DAV}getcontenttype") or "",
                        "modified": prop.findtext(f"{DAV}getlastmodified") or ""})
        if len(entries) >= MAX_ENTRIES:
            break
    return entries


async def list_folder(runner: RestRunner, operation: Operation, arguments: dict[str, Any]) -> dict[str, Any]:
    url, query, _ = runner.build(operation, arguments)
    if not url.endswith("/"):
        url += "/"
    probe = Operation(operation.name, operation.summary, method="PROPFIND",
                      headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
    status, raw, _ = await runner.exchange(probe, url, query, PROPFIND_BODY)
    if status != 207:
        raise runner.failure(operation, status, raw)
    entries = parse_multistatus(raw, urlsplit(url).path)
    return {"entries": entries, "truncated": len(entries) >= MAX_ENTRIES}
