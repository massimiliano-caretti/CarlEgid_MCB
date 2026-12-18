"""
Memories checked before use (SG-8): the references a memory names are probed before the memory reaches the model,
and a stale one is marked where it is written ("config/old.yaml [stale: no longer exists]"), so the model never
recommends it as current. Fresh references and memories with none reach the model unchanged.

    for_turn(services, memories, ...)   the memories of a turn with their stale references marked (copies; the stored
                                        memories never change). Only for a user with computer access (the owner):
                                        nobody else learns what this computer holds. A memory the user chose to ignore
                                        (memory panel, same text) is left as it is
    report(services, memories, ...)    the memory panel's view: per memory its stale and unchecked references
    check(memory_id, text, context)     the findings of one memory, cached by (memory id, text hash, context) for
                                        CACHE_TTL_S: a turn pays a hash and a lookup per memory

Cost: a memory naming nothing checkable costs a hash and one dict lookup; the probes are stat calls, a cached read of
a source file, one shutil.which and, for a local address only, a HEAD of at most URL_CONNECT_S + URL_READ_S
(probes.py). MEMORY_BUDGET_S caps the probes of one memory (the rest stay unchecked), TURN_CAP_S the whole step (the
memories then pass unmarked).
memory.reference_checks: false = nothing is checked, the memories as before.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import ipaddress
import logging
import time
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView
from engine.memory.reference_checks.extract import URL, Reference, references
from engine.memory.reference_checks.ignored import ignored_checks
from engine.memory.reference_checks.probes import STALE, UNCHECKED, Finding, ProbeContext, probe, probe_addresses

logger = logging.getLogger(__name__)

APP_ROOT = Path(__file__).resolve().parents[3]       # CarlEgid's own folder: a root for its own files and modules
CACHE_TTL_S = 60.0
CACHE_MAX = 4096
MEMORY_BUDGET_S = 0.02
TURN_CAP_S = 0.5
PANEL_CONCURRENCY = 8
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".internal", ".localhost")

_extracted: dict[str, tuple[Reference, ...]] = {}
_results: dict[tuple, tuple[float, tuple[Finding, ...]]] = {}


# --------------------------------------------------------------------------- #
# Context: roots, settings, the configured local services
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "memory", None), "reference_checks", True))


_sections: frozenset[str] | None = None


def settings_sections() -> frozenset[str]:
    """The top-level sections of the settings schema: a dotted name starting with one is a settings key."""
    global _sections
    if _sections is None:
        from engine.core.settings.root import Settings

        _sections = frozenset(field.name for field in dataclasses.fields(Settings))
    return _sections


def _private_host(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host == "localhost" or host.endswith(LOCAL_SUFFIXES)
    return address.is_private or address.is_loopback or address.is_link_local


def _fields(value: Any) -> list[tuple[str, Any]]:
    """(name, value) of a settings object's own fields (a dataclass's, or a plain object's attributes)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return [(field.name, getattr(value, field.name, None)) for field in dataclasses.fields(value)]
    return list(getattr(value, "__dict__", {}).items()) if not isinstance(value, (str, int, float, dict, list)) else []


_origins: tuple[Any, frozenset[str]] = (None, frozenset())


def configured_origins(settings: Any) -> frozenset[str]:
    """Origins of the services the settings point at on this computer or a private address (any section's *url)."""
    global _origins
    if settings is None:
        return frozenset()
    if _origins[0] is settings:
        return _origins[1]
    from engine.core.platform.network import url_origin

    found = set()
    for _, section in _fields(settings):
        for name, url in _fields(section):
            if name.endswith("url") and isinstance(url, str) and (origin := url_origin(url)):
                if _private_host(origin.split("://", 1)[1].rsplit(":", 1)[0]):
                    found.add(origin)
    _origins = (settings, frozenset(found))
    return _origins[1]


def context_for(settings: Any, project_root: Path | None = None, files: bool = True) -> ProbeContext:
    roots = tuple(dict.fromkeys(root for root in (project_root, APP_ROOT) if root is not None))
    return ProbeContext(roots=roots, settings=settings, local_origins=configured_origins(settings), files=files)


# --------------------------------------------------------------------------- #
# One memory: extraction and probes, cached
# --------------------------------------------------------------------------- #

def content_hash(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", "replace"), digest_size=8).hexdigest()


def references_of(text: str, digest: str | None = None) -> tuple[Reference, ...]:
    digest = digest or content_hash(text)
    found = _extracted.get(digest)
    if found is None:
        if len(_extracted) >= CACHE_MAX:
            _extracted.clear()
        found = _extracted[digest] = references(text, settings_sections())
    return found


def _unchecked(reference: Reference, code: str) -> Finding:
    return Finding(reference.kind, reference.ref, UNCHECKED, code, (), reference.start, reference.end)


async def check(memory_id: str, text: str, context: ProbeContext, fresh: bool = False) -> tuple[Finding, ...]:
    """The findings of a memory's text (ok, stale and unchecked references, in the order they are written)."""
    digest = content_hash(text)
    found = references_of(text, digest)
    if not found:
        return ()
    key = (memory_id, digest, context.key())
    now = time.monotonic()
    cached = _results.get(key)
    if cached and cached[0] > now and not fresh:
        return cached[1]
    findings: list[Finding] = []
    addresses = [reference for reference in found if reference.kind == URL]
    started = time.perf_counter()
    for reference in found:
        if reference.kind == URL:
            continue
        if time.perf_counter() - started > MEMORY_BUDGET_S:
            findings.append(_unchecked(reference, "budget"))
            continue
        finding = probe(reference, context)
        if finding is not None:
            findings.append(finding)
    if addresses:
        findings += await probe_addresses(addresses, context)
    result = tuple(sorted(findings, key=lambda finding: finding.start))
    if len(_results) >= CACHE_MAX:
        _results.clear()
    _results[key] = (now + CACHE_TTL_S, result)
    return result


def marked(text: str, findings: list[Finding] | tuple[Finding, ...]) -> str:
    """The text with "[stale: reason]" after every stale reference."""
    for finding in sorted((f for f in findings if f.status == STALE), key=lambda f: f.end, reverse=True):
        text = f"{text[:finding.end]} [stale: {finding.text()}]{text[finding.end:]}"
    return text


# --------------------------------------------------------------------------- #
# The turn and the memory panel
# --------------------------------------------------------------------------- #

async def _marked_memories(services: SettingsView, memories: list[dict], user_id: str | None,
                           context: ProbeContext) -> list[dict]:
    texts = [str(memory.get("content") or "") for memory in memories]
    results = await asyncio.gather(*(check(str(memory.get("id") or memory.get("name") or ""), text, context)
                                     for memory, text in zip(memories, texts)))
    out, ignored = [], None
    for memory, text, findings in zip(memories, texts, results):
        if any(finding.status == STALE for finding in findings):
            ignored = ignored or ignored_checks(services.settings.paths.memory_dir)
            if not ignored.has(user_id, str(memory.get("id") or ""), content_hash(text)):
                memory = {**memory, "content": marked(text, findings)}
        out.append(memory)
    return out


async def for_turn(services: SettingsView, memories: list[dict], *, user_id: str | None, computer: bool,
                   project_root: Path | None = None, remote: bool = False) -> list[dict]:
    """The memories of a turn with their stale references marked; unchanged when nothing is stale."""
    if not memories or not computer or not enabled(services.settings):
        return memories
    if not any(references_of(str(memory.get("content") or "")) for memory in memories):
        return memories                   # the usual turn: a hash and a lookup per memory, no task, no probe
    context = context_for(services.settings, project_root, files=not remote)
    try:
        return await asyncio.wait_for(_marked_memories(services, memories, user_id, context), TURN_CAP_S)
    except Exception as exc:              # a help: the memories pass as they are
        logger.warning("Memory reference checks skipped: %s", exc or type(exc).__name__)
        return memories


async def report(services: SettingsView, memories: list[dict], *, user_id: str | None, computer: bool,
                 fresh: bool = False) -> dict:
    """{"checked": bool, "memories": {id: {"hash", "ignored", "stale": [...], "unchecked": [...]}}}: only the memories
    with a stale or unchecked reference; nothing is probed for a user without computer access."""
    checked = computer and enabled(services.settings)
    if not checked:
        return {"checked": False, "memories": {}}
    context = context_for(services.settings)
    gate = asyncio.Semaphore(PANEL_CONCURRENCY)

    async def one(memory: dict) -> tuple[Finding, ...]:
        async with gate:
            return await check(str(memory.get("id") or ""), str(memory.get("content") or ""), context, fresh=fresh)

    results = await asyncio.gather(*(one(memory) for memory in memories))
    ignored = ignored_checks(services.settings.paths.memory_dir)
    entries = {}
    for memory, findings in zip(memories, results):
        stale = [finding.to_dict() for finding in findings if finding.status == STALE]
        unchecked = [finding.to_dict() for finding in findings if finding.status == UNCHECKED]
        if stale or unchecked:
            digest = content_hash(str(memory.get("content") or ""))
            entries[str(memory["id"])] = {"hash": digest, "ignored": ignored.has(user_id, str(memory["id"]), digest),
                                          "stale": stale, "unchecked": unchecked}
    return {"checked": True, "memories": entries}


def ignore(services: SettingsView, user_id: str | None, memory: dict) -> str:
    """The memory's stale references ignored for its current text (the memory panel's Ignore); returns the hash."""
    digest = content_hash(str(memory.get("content") or ""))
    ignored_checks(services.settings.paths.memory_dir).ignore(user_id, str(memory["id"]), digest)
    return digest


__all__ = ["APP_ROOT", "CACHE_TTL_S", "MEMORY_BUDGET_S", "TURN_CAP_S", "check", "configured_origins", "content_hash",
           "context_for", "enabled", "for_turn", "ignore", "marked", "references_of", "report", "settings_sections"]
