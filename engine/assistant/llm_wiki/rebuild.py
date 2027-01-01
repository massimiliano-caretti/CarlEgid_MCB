"""
The rebuild of a page from its immutable sources (docs/LLM_WIKI.md "Rebuild"): the answer to summary drift (a page
rewritten so often that errors compound) and to an altered or stale page. The page's earlier text is NOT given to
the model: only the sources it cites, found by the content hash the page recorded, so a wrong claim of an earlier
revision cannot survive into the new one.

    plan(wiki, slug, latest)       which source versions the rebuild reads (by hash), which it cannot use and why;
                                   refused when no intact source is left (a page resting only on other pages)
    messages(wiki, plan)           the model's prompt: the conventions, the page's title, kind and links, the sources
    rebuild(wiki, slug, write,...) asks `write` (an async callable: messages -> markdown) and keeps the answer as a
                                   new revision with its provenance: the sources and their hashes, the model, and a
                                   "rebuilt" record (the previous revision, the date, the sources left out); the
                                   drift count of the check starts again from this revision

How a cited source is found: the version the page cites when its text still hashes to what the page recorded;
otherwise another version of the same document holding exactly that hash (a hand-edited file is never read);
with `latest`, the newest intact version of each document (a stale page brought up to date). The caller brings the
model call: the wiki itself still never calls one (wiki_add kind "rebuild" passes the turn's model).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from engine.assistant.llm_wiki import catalogue
from engine.assistant.llm_wiki.pages import digest, slug_of
from engine.assistant.llm_wiki.store import Wiki, WikiError, base_of

MAX_PROMPT_SOURCE_CHARS = 24_000         # all the sources together: a 1.7-9B model's context stays small
THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)
FENCE = re.compile(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", re.DOTALL)

INSTRUCTIONS = (
    "You rebuild one page of a knowledge base from its sources. Write the page's body in markdown from the sources "
    "below ONLY: do not add facts they do not state, keep numbers and dates exactly as written, and name the "
    "source of a fact when sources disagree. Link the subjects that have their own page as [[Their title]]. Put a "
    "fact other pages may contradict in a final '## Facts' section as '- attribute: value'. Answer with the body "
    "only: no title line, no preamble, no code fence.")

Writer = Callable[[list[dict]], Awaitable[str]]


@dataclass
class Plan:
    slug: str
    title: str
    kind: str
    revision: int
    use: list[str] = field(default_factory=list)          # source ids the rebuild reads, in the page's order
    left_out: list[dict] = field(default_factory=list)    # {"source", "why"} for each cited source not usable
    links: list[str] = field(default_factory=list)        # the page's current [[links]] (kept as hints)


def _intact(wiki: Wiki, source_id: str) -> bool:
    record = wiki.source_text(source_id)
    return record is not None and digest(record.body) == str(record.meta.get("sha256") or "")


def _by_hash(wiki: Wiki, cited_id: str, cited_hash: str) -> str | None:
    """The intact version of the cited document whose recorded hash is the one the page cited."""
    for candidate in [cited_id, *wiki.versions(base_of(cited_id))]:
        meta = wiki.sources.get(candidate)
        if meta is not None and (not cited_hash or meta.meta.get("sha256") == cited_hash) and _intact(wiki, candidate):
            return candidate
    return None


def _newest_intact(wiki: Wiki, cited_id: str) -> str | None:
    for candidate in reversed(wiki.versions(base_of(cited_id))):
        if _intact(wiki, candidate):
            return candidate
    return None


def plan(wiki: Wiki, slug: str, latest: bool = False) -> Plan:
    wiki.load()
    with wiki.lock:
        record = wiki.pages.get(slug_of(slug))
        if record is None:
            raise WikiError(f"no page {slug!r}: wiki_search finds its name")
        found = Plan(record.slug, record.title, str(record.meta.get("kind") or "note"),
                     int(record.meta.get("revision") or 1),
                     links=[wiki.pages[link].title if link in wiki.pages else link for link in record.links])
        for ref in record.meta.get("sources") or []:
            cited, hashed = str(ref.get("id") or ""), str(ref.get("sha256") or "")
            chosen = _newest_intact(wiki, cited) if latest else _by_hash(wiki, cited, hashed)
            if chosen is None:
                why = "no intact version" if latest else "no intact version holds the cited text (edited by hand?)"
                found.left_out.append({"source": cited, "why": why})
            elif chosen not in found.use:
                found.use.append(chosen)
        if not found.use:
            reason = ("it rests on no source, only on other pages" if not record.meta.get("sources")
                      else "none of its sources is intact")
            raise WikiError(f"the page {found.slug!r} cannot be rebuilt: {reason}. Add its sources again "
                            "(wiki_add kind 'source') and rewrite it from them.")
        return found


def messages(wiki: Wiki, found: Plan) -> list[dict]:
    """The prompt: instructions, then the page's name and links, then each source (the whole set capped)."""
    budget = MAX_PROMPT_SOURCE_CHARS
    blocks = []
    for source_id in found.use:
        record = wiki.source_text(source_id)
        text = record.body if record is not None else ""
        if len(text) > budget:
            text = text[:max(0, budget)].rstrip() + "\n[... cut: the prompt's limit]"
        budget -= len(text)
        title = record.meta.get("title", source_id) if record is not None else source_id
        blocks.append(f"### Source {source_id} ({title})\n{text}")
        if budget <= 0:
            break
    hints = ", ".join(f"[[{link}]]" for link in found.links[:30]) or "none"
    user = (f"Page title: {found.title}\nPage kind: {found.kind}\nPages it linked to (link them again only where "
            f"the sources support it): {hints}\n\n" + "\n\n".join(blocks))
    return [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": user}]


def clean(text: str) -> str:
    """The body as the model wrote it, without a thinking block, a code fence or a repeated title line."""
    body = THINK.sub("", str(text or "")).strip()
    fenced = FENCE.match(body)
    if fenced:
        body = fenced.group(1).strip()
    lines = body.splitlines()
    if lines and lines[0].startswith("# "):
        body = "\n".join(lines[1:]).strip()
    return body


def keep(wiki: Wiki, found: Plan, body: str, model: str, by: str) -> dict:
    """The rebuilt body as a new revision (refused when another writer revised the page meanwhile)."""
    body = clean(body)
    if not body:
        raise WikiError("the model gave an empty page: nothing was written, the page is unchanged")
    rebuilt = {"previous_revision": found.revision, "revision": found.revision + 1, "at": catalogue.now(),
               "sources": list(found.use), **({"left_out": found.left_out} if found.left_out else {})}
    done = wiki.write_page(found.title, body, found.kind, found.use, [], model, by,
                           expected_revision=found.revision, rebuilt=rebuilt)
    return {**done, "status": "rebuilt", "sources": list(found.use), "left_out": found.left_out}


async def rebuild(wiki: Wiki, slug: str, write: Writer, model: str, by: str, latest: bool = False) -> dict:
    """Plans, asks the model (the caller's `write`), keeps the result; the file work runs off the event loop."""
    import asyncio

    found = await asyncio.to_thread(plan, wiki, slug, latest)
    prompt = await asyncio.to_thread(messages, wiki, found)
    body = await write(prompt)
    return await asyncio.to_thread(keep, wiki, found, body, model, by)


def generation(meta: dict) -> int:
    """The writes since the page's last rebuild (or since it was created): what the drift check counts."""
    revision = int(meta.get("revision") or 1)
    rebuilt = meta.get("rebuilt")
    start = int(rebuilt.get("revision") or 1) if isinstance(rebuilt, dict) else 1
    return revision - start + 1


__all__ = ["Plan", "clean", "generation", "keep", "messages", "plan", "rebuild"]
