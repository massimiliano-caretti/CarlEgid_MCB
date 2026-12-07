"""
One wiki on disk and in memory (docs/LLM_WIKI.md "Storage"): its folder holds

    SCHEMA.md            the conventions (written once, then the owner's)
    sources/<id>.md      what was read, never edited: a changed document is a new version "<name>~2"
    pages/<slug>.md      the pages, each with its record: kind, sources and pages it rests on (with their hash /
                         revision), who wrote it with which model and when, its revision
    history/<slug>/      the earlier revisions of each page (the newest `history_keep`)
    index.md, log.md     the catalogue and the event log (catalogue.py)

Every method is synchronous and runs under the wiki's lock: the tools call them through asyncio.to_thread, so
the event loop never waits on a file. The store never calls a model: the writer (an agent, an account, an MCP client)
brings the text and names its model (a rebuild from the sources, rebuild.py, gets its text from the caller's model too).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from engine.assistant.llm_wiki import catalogue
from engine.assistant.llm_wiki.pages import KINDS, Record, digest, links_of, parse, render, slug_of
from engine.assistant.llm_wiki.schema_text import SCHEMA
from engine.assistant.llm_wiki.search import PageIndex

SOURCE_ORIGINS = ("document", "reading", "web", "conversation", "note")
VERSION_MARK = "~"
SPECIAL = {"schema": "SCHEMA.md", "index": "index.md"}


class WikiError(ValueError):
    """A request the wiki refuses (the message says why and how to fix it)."""


@dataclass(frozen=True)
class Limits:
    max_page_chars: int = 40_000
    max_source_chars: int = 2_000_000
    history_keep: int = 20

    @classmethod
    def of(cls, settings) -> "Limits":
        return cls(int(getattr(settings, "max_page_chars", cls.max_page_chars)),
                   int(getattr(settings, "max_source_chars", cls.max_source_chars)),
                   int(getattr(settings, "history_keep", cls.history_keep)))


def base_of(source_id: str) -> str:
    """The document a source version belongs to ("darwin-notes~3" -> "darwin-notes")."""
    return source_id.split(VERSION_MARK, 1)[0]


def version_of(source_id: str) -> int:
    _, _, number = source_id.partition(VERSION_MARK)
    return int(number) if number.isdigit() else 1


class Wiki:
    def __init__(self, root: Path, limits: Limits | None = None):
        self.root = Path(root)
        self.limits = limits or Limits()
        self.lock = threading.RLock()
        self.pages: dict[str, Record] = {}
        self.sources: dict[str, Record] = {}           # header only (the body is read on demand)
        self.index = PageIndex()
        self._loaded = False

    # ----------------------------------------------------------------------- #
    # Loading
    # ----------------------------------------------------------------------- #

    @property
    def pages_dir(self) -> Path:
        return self.root / "pages"

    @property
    def sources_dir(self) -> Path:
        return self.root / "sources"

    def load(self) -> None:
        """Creates the folders and SCHEMA.md the first time; reads every page and every source's header once."""
        with self.lock:
            if self._loaded:
                return
            for folder in (self.pages_dir, self.sources_dir, self.root / "history"):
                folder.mkdir(parents=True, exist_ok=True)
            schema = self.root / "SCHEMA.md"
            if not schema.exists():
                schema.write_text(SCHEMA, encoding="utf-8")
            for path in sorted(self.pages_dir.glob("*.md")):
                self.pages[path.stem] = parse(path.stem, path.read_text(encoding="utf-8"))
            for path in sorted(self.sources_dir.glob("*.md")):
                record = parse(path.stem, path.read_text(encoding="utf-8"))
                self.sources[path.stem] = Record(path.stem, record.meta, "")
            self._rebuild_index()
            self._loaded = True

    def _rebuild_index(self) -> None:
        self.index = PageIndex()
        for slug, record in self.pages.items():
            self.index.put(slug, record.title, record.body)

    # ----------------------------------------------------------------------- #
    # Sources (immutable)
    # ----------------------------------------------------------------------- #

    def versions(self, base: str) -> list[str]:
        """The versions of a document, oldest first."""
        return sorted((sid for sid in self.sources if base_of(sid) == base), key=version_of)

    def latest(self, source_id: str) -> str:
        found = self.versions(base_of(source_id))
        return found[-1] if found else source_id

    def add_source(self, title: str, text: str, origin: str = "document", url: str = "", by: str = "") -> dict:
        """Keeps a source as it is; the same text again is the same source, a changed one a new version."""
        self.load()
        text = str(text or "").strip()
        if not text:
            raise WikiError("the source has no text: give the text that was read")
        if len(text) > self.limits.max_source_chars:
            raise WikiError(f"the source has {len(text)} characters, more than {self.limits.max_source_chars}")
        origin = origin if origin in SOURCE_ORIGINS else "document"
        base = slug_of(title) or "source"
        hashed = digest(text)
        with self.lock:
            versions = self.versions(base)
            same = next((sid for sid in versions if self.sources[sid].meta.get("sha256") == hashed), None)
            if same is not None:
                return {"id": same, "status": "unchanged", "version": version_of(same)}
            number = version_of(versions[-1]) + 1 if versions else 1
            source_id = base if number == 1 else f"{base}{VERSION_MARK}{number}"
            meta = {"title": str(title).strip() or base, "kind": "source", "origin": origin, "url": str(url or ""),
                    "sha256": hashed, "chars": len(text), "version": number, "added_at": catalogue.now(),
                    "added_by": by or "?"}
            if versions:
                meta["replaces"] = versions[-1]
            with (self.sources_dir / f"{source_id}.md").open("x", encoding="utf-8") as handle:   # never overwritten
                handle.write(render(meta, text))
            self.sources[source_id] = Record(source_id, meta, "")
            catalogue.append_log(self.root / "log.md", catalogue.log_line("source", source_id, by, origin))
            return {"id": source_id, "status": "added" if number == 1 else "new_version", "version": number,
                    **({"replaces": versions[-1]} if versions else {})}

    def source_text(self, source_id: str) -> Record | None:
        if source_id not in self.sources:
            return None
        path = self.sources_dir / f"{source_id}.md"
        return parse(source_id, path.read_text(encoding="utf-8")) if path.exists() else None

    # ----------------------------------------------------------------------- #
    # Pages
    # ----------------------------------------------------------------------- #

    def write_page(self, title: str, body: str, kind: str = "note", sources: list[str] | None = None,
                   pages: list[str] | None = None, model: str = "", by: str = "",
                   expected_revision: int | None = None, summary: str = "", rebuilt: dict | None = None) -> dict:
        """
        Writes a page (new, or a new revision kept in history/). Refused: no provenance, an unknown source or page,
        a revision other than `expected_revision` (another writer got there first), an oversized body. `rebuilt`:
        the record of a rebuild from the sources (rebuild.py); a later ordinary revision keeps the last one, so the
        drift check counts the rewrites since it.
        """
        self.load()
        body = str(body or "").strip()
        slug = slug_of(title)
        if not slug or not body:
            raise WikiError("a page needs a title and a body")
        if len(body) > self.limits.max_page_chars:
            raise WikiError(f"the page has {len(body)} characters, more than {self.limits.max_page_chars}: "
                            "split it into concept pages linked with [[...]]")
        kind = kind if kind in KINDS else "note"
        with self.lock:
            source_refs, page_refs = self._provenance(slug, sources or [], pages or [])
            old = self.pages.get(slug)
            revision = int(old.meta.get("revision") or 1) if old else 0
            if expected_revision is not None and int(expected_revision) != revision:
                raise WikiError(f"the page {slug!r} is at revision {revision}, not {expected_revision}: read it "
                                "again and merge, then write with its current revision")
            writer = {"model": str(model or "unknown"), "by": by or "?", "at": catalogue.now()}
            meta = {"title": str(title).strip(), "kind": kind, "summary": str(summary or "").strip()[:200],
                    "sources": source_refs, "pages": page_refs, "revision": revision + 1,
                    "created": (old.meta.get("created") if old else None) or writer, "written": writer}
            if not meta["summary"]:
                meta.pop("summary")
            last_rebuild = rebuilt or (old.meta.get("rebuilt") if old is not None else None)
            if isinstance(last_rebuild, dict):
                meta["rebuilt"] = last_rebuild
            if old is not None:
                self._keep_history(old)
            catalogue.write_text(self.pages_dir / f"{slug}.md", render(meta, body))
            self.pages[slug] = Record(slug, meta, body)
            self.index.put(slug, meta["title"], body)
            if self.index.needs_rebuild():
                self._rebuild_index()
            catalogue.write_text(self.root / "index.md", catalogue.index_text(self.pages, len(self.sources)))
            catalogue.append_log(self.root / "log.md",
                                 catalogue.log_line("page" if old is None else "revision", slug, by,
                                                    f"r{revision + 1} {writer['model']}"))
            links = links_of(body)
            return {"slug": slug, "revision": revision + 1, "status": "added" if old is None else "revised",
                    "links": links, "missing_links": [link for link in links if link not in self.pages]}

    def _provenance(self, slug: str, sources: list[str], pages: list[str]) -> tuple[list[dict], list[dict]]:
        if not sources and not pages:
            raise WikiError("a page must name what it rests on: the source ids it summarises (wiki_add kind "
                            "'source' first) or the pages it builds on")
        unknown = [sid for sid in sources if sid not in self.sources]
        if unknown:
            raise WikiError(f"unknown source ids {unknown}: add each source first (its id comes back)")
        wanted = [slug_of(name) for name in pages]
        missing = [name for name in wanted if name not in self.pages or name == slug]
        if missing:
            raise WikiError(f"unknown pages {missing} (or the page itself): a page rests on existing pages")
        source_refs = [{"id": sid, "sha256": self.sources[sid].meta.get("sha256", "")}
                       for sid in dict.fromkeys(sources)]
        page_refs = [{"slug": name, "revision": int(self.pages[name].meta.get("revision") or 1)}
                     for name in dict.fromkeys(wanted)]
        return source_refs, page_refs

    def _keep_history(self, old: Record) -> None:
        folder = self.root / "history" / old.slug
        folder.mkdir(parents=True, exist_ok=True)
        revision = int(old.meta.get("revision") or 1)
        catalogue.write_text(folder / f"{revision:05d}.md", render(old.meta, old.body))
        kept = sorted(folder.glob("*.md"))
        for path in kept[:max(0, len(kept) - max(1, self.limits.history_keep))]:
            path.unlink()                                  # only the wiki's own copies of earlier revisions

    def history(self, slug: str) -> list[int]:
        folder = self.root / "history" / slug
        return sorted(int(path.stem) for path in folder.glob("*.md") if path.stem.isdigit()) if folder.is_dir() else []

    def revision_of(self, slug: str, revision: int) -> Record | None:
        current = self.pages.get(slug)
        if current is not None and int(current.meta.get("revision") or 1) == revision:
            return current
        path = self.root / "history" / slug / f"{revision:05d}.md"
        return parse(slug, path.read_text(encoding="utf-8")) if path.exists() else None

    def file_answer(self, question: str, answer: str, pages: list[str] | None = None,
                    sources: list[str] | None = None, model: str = "", by: str = "") -> dict:
        """An answer kept as a page of kind "answer", with the pages and sources it used."""
        question = " ".join(str(question or "").split())
        if not question:
            raise WikiError("the answer needs the question it answers")
        title = question if len(question) <= 100 else question[:99].rstrip() + "…"
        body = f"**Question:** {question}\n\n{str(answer or '').strip()}"
        return self.write_page(title, body, "answer", sources, pages, model, by)

    # ----------------------------------------------------------------------- #
    # Reading and searching
    # ----------------------------------------------------------------------- #

    def special(self, name: str) -> str | None:
        """SCHEMA.md or index.md by name ("schema", "index"); "log" gives the last events."""
        self.load()
        key = name.strip().lower().removesuffix(".md")
        if key == "log":
            return "\n".join(catalogue.log_tail(self.root / "log.md", 50)) or "(no event yet)"
        file = SPECIAL.get(key)
        if file is None:
            return None
        path = self.root / file
        return path.read_text(encoding="utf-8") if path.exists() else catalogue.index_text(self.pages, len(self.sources))

    def search(self, query: str, top_k: int = 8, kind: str = "") -> list[dict]:
        self.load()
        with self.lock:
            hits = self.index.search(query, top_k * 4 if kind else top_k)
            rows = []
            for slug, score in hits:
                record = self.pages[slug]
                if kind and record.meta.get("kind") != kind:
                    continue
                rows.append({"slug": slug, "title": record.title, "kind": record.meta.get("kind", "note"),
                             "score": score, "revision": record.meta.get("revision", 1),
                             "summary": record.meta.get("summary") or _snippet(record.body, query)})
                if len(rows) >= top_k:
                    break
            return rows


def _snippet(body: str, query: str, width: int = 200) -> str:
    """The part of the body around the first query word found (or its start)."""
    lowered = body.lower()
    positions = [lowered.find(word) for word in query.lower().split() if len(word) > 2]
    start = min((p for p in positions if p >= 0), default=0)
    start = max(0, start - width // 3)
    text = " ".join(body[start:start + width].split())
    return ("…" if start else "") + text + ("…" if start + width < len(body) else "")
