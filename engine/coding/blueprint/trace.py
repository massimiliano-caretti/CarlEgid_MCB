"""
Which code and which proofs serve which need, read from the project itself.

    # need: N-03                      a comment or docstring line in any language (several: "need: N-03, N-07")
    # need: export-pdf/N-03           the same, naming its blueprint (needed when a project has several)
    def test_n03_c2_rejects_empty():  a proof: a test named after its need and scenario ("c2" = the second case);
                                      in tests/.../test_bp_<blueprint>.py it belongs to that blueprint

A file is read only when its size or mtime changed since the last index (.carlegid/cache/trace.json), and its text is
searched only when it holds "need" or "test_n" at all; Python files with a tag are parsed once to name the function
or class around it. The report tells, for each need, its code and its proofs; the tags that name no need of any
blueprint (orphans); and, for a settled need, whether it drifted: it asks something else now (its digest moved), or
a file that served it changed or vanished, or new code was tagged for it since its proofs last passed.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.blueprint import listing, store
from engine.coding.blueprint.model import Blueprint
from engine.core.atomic_write import atomic_write

CACHE_FILE = "trace.json"
CACHE_VERSION = 1
TAG = re.compile(r"\bneed\s*[:=]\s*((?:[a-z0-9-]+/)?N-\d{2,3}(?:\s*,\s*(?:[a-z0-9-]+/)?N-\d{2,3})*)", re.IGNORECASE)
ID = re.compile(r"(?:([a-z0-9-]+)/)?(N-\d{2,3})", re.IGNORECASE)
PROOF_FILE = re.compile(r"(?:^|/)test_bp_([a-z0-9_]+)\.py$")
PROOF = re.compile(r"\bdef\s+(test_n(\d{2,3})_c(\d+)\w*)\s*\(")
MARKS = (b"need", b"Need", b"NEED", b"test_n")      # on the raw bytes: most files are never decoded


@dataclass
class Place:
    path: str
    line: int
    symbol: str = ""                       # the function / class around the tag, Python only

    def to_dict(self) -> dict:
        return {"path": self.path, "line": self.line, **({"symbol": self.symbol} if self.symbol else {})}


@dataclass
class Proof:
    need: str
    case: int
    path: str
    test: str
    line: int

    @property
    def node(self) -> str:
        return f"{self.path}::{self.test}"

    def to_dict(self) -> dict:
        return {"need": self.need, "case": self.case, "node": self.node, "line": self.line}


@dataclass
class TraceIndex:
    code: dict[str, list[Place]] = field(default_factory=dict)       # need -> tagged places outside tests
    tested: dict[str, list[Place]] = field(default_factory=dict)     # need -> tagged places inside tests
    proofs: dict[str, list[Proof]] = field(default_factory=dict)     # need -> proofs
    files: int = 0
    read: int = 0                                                    # files read this time (the rest from cache)

    def view(self, slug: str) -> TraceIndex:
        """The index as one blueprint sees it: its qualified tags ("slug/N-03") and the unqualified ones, as "N-03"."""
        def pick(source: dict) -> dict:
            out: dict = {}
            for key, items in source.items():
                owner, _, need = key.rpartition("/")
                if owner in ("", slug):
                    out.setdefault(need, []).extend(items)
            return out
        return TraceIndex(pick(self.code), pick(self.tested), pick(self.proofs), self.files, self.read)

    def unqualified(self) -> int:
        return sum(len(items) for source in (self.code, self.tested, self.proofs) for key, items in source.items()
                   if "/" not in key)

    def needs(self) -> set[str]:
        return set(self.code) | set(self.tested) | set(self.proofs)

    def files_of(self, need: str) -> list[str]:
        return sorted({place.path for place in self.code.get(need, []) + self.tested.get(need, [])}
                      | {proof.path for proof in self.proofs.get(need, [])})


def _symbols(text: str) -> list[tuple[int, int, str]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min([node.lineno] + [item.lineno for item in node.decorator_list])
            spans.append((start, node.end_lineno or node.lineno, node.name))
    return sorted(spans, key=lambda span: span[1] - span[0])          # innermost first


EMPTY = {"tags": [], "proofs": []}
TAG_WORDS = ("need", "Need", "NEED")
PROOF_WORD = "def test_n"


def _hits(text: str) -> list[re.Match]:
    """The tag and proof matches in text order: a literal search finds the few places, the regex runs only there
    (a case-insensitive regex over the whole text cost 1.2 s on a 5,000-file project; this, a tenth)."""
    found = []
    for word in TAG_WORDS:
        start = text.find(word)
        while start >= 0:
            if start == 0 or not (text[start - 1].isalnum() or text[start - 1] == "_"):
                match = TAG.match(text, start)
                if match:
                    found.append(match)
            start = text.find(word, start + 4)
    start = text.find(PROOF_WORD)
    while start >= 0:
        match = PROOF.match(text, start)
        if match:
            found.append(match)
        start = text.find(PROOF_WORD, start + 10)
    return sorted(found, key=lambda match: match.start())


def scan_text(path: str, text: str) -> dict:
    """The tags and proofs of one file's text (the cache entry, without its stamp)."""
    tags, proofs = [], []
    line, at = 1, 0
    for found in _hits(text):
        line += text.count("\n", at, found.start())            # one pass over the text, never split into lines
        at = found.start()
        if found.re is TAG:
            tags += [[_key(slug, need), line] for slug, need in ID.findall(found.group(1))]
        else:
            proofs.append([f"N-{found.group(2)}", int(found.group(3)), found.group(1), line])
    owner = PROOF_FILE.search(path)
    if owner:
        proofs = [[_key(owner.group(1).replace("_", "-"), need), *rest] for need, *rest in proofs]
    if tags and path.endswith(".py"):
        spans = _symbols(text)
        for tag in tags:
            tag.append(next((name for start, end, name in spans if start <= tag[1] <= end), ""))
    return {"tags": tags, "proofs": proofs}


def _key(slug: str, need: str) -> str:
    return f"{slug.lower()}/{need.upper()}" if slug else need.upper()


def _load_cache(project: Path) -> dict:
    try:
        data = json.loads((store.cache_dir(project) / CACHE_FILE).read_text(encoding="utf-8"))
        return data["files"] if data.get("version") == CACHE_VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def index(project: Path | str, files: list[str] | None = None, use_cache: bool = True) -> TraceIndex:
    root = Path(project)
    files = listing.source_files(root) if files is None else files
    hidden = root / store.HOME / "proofs"                # the proofs live out of git's sight (store.ensure_ignored)
    if hidden.is_dir():
        files = [*files, *(path.relative_to(root).as_posix() for path in sorted(hidden.glob("test_*.py"))
                           if path.relative_to(root).as_posix() not in files)]
    cache = _load_cache(root) if use_cache else {}
    fresh: dict[str, dict] = {}
    found = TraceIndex(files=len(files))
    for relative in files:
        try:
            stat = (root / relative).stat()
        except OSError:
            continue
        entry = cache.get(relative)
        if not entry or entry.get("m") != stat.st_mtime_ns or entry.get("s") != stat.st_size:
            try:
                data = (root / relative).read_bytes()
            except OSError:
                continue
            marks = scan_text(relative, data.decode("utf-8", "replace")) if any(mark in data for mark in MARKS) else EMPTY
            entry = {"m": stat.st_mtime_ns, "s": stat.st_size, **marks}
            found.read += 1
        fresh[relative] = entry
        test_file = listing.is_test(relative)
        for need, line, *symbol in entry["tags"]:
            target = found.tested if test_file else found.code
            target.setdefault(need, []).append(Place(relative, line, symbol[0] if symbol else ""))
        for need, case, test, line in entry["proofs"]:
            found.proofs.setdefault(need, []).append(Proof(need, case, relative, test, line))
    if use_cache and (found.read or set(fresh) != set(cache)):
        cache_dir = store.cache_dir(root)
        cache_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(cache_dir / CACHE_FILE, json.dumps({"version": CACHE_VERSION, "files": fresh},
                                                        separators=(",", ":")))
    return found


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()[:16]


def snapshot(project: Path | str, trace: TraceIndex, need: str) -> dict[str, str]:
    root = Path(project)
    return {path: file_digest(root / path) for path in trace.files_of(need)}


def drift(project: Path | str, blueprint: Blueprint, trace: TraceIndex) -> dict[str, list[str]]:
    """need id -> why its settlement no longer holds ([] reasons are not listed)."""
    root = Path(project)
    found: dict[str, list[str]] = {}
    for need_id, settled in sorted(blueprint.settled.items()):
        need = blueprint.need(need_id)
        reasons = []
        if need is None:
            reasons.append("the need is gone from the blueprint")
        elif settled.get("digest") != need.digest():
            reasons.append("it asks something else now")
        before = dict(settled.get("files") or {})
        for path, digest in sorted(before.items()):
            now = file_digest(root / path)
            if not now:
                reasons.append(f"{path} is gone")
            elif now != digest:
                reasons.append(f"{path} changed")
        for path in trace.files_of(need_id):
            if path not in before:
                reasons.append(f"{path} was tagged for it since")
        if reasons:
            found[need_id] = reasons
    return found


def orphans(trace: TraceIndex, blueprints: list[Blueprint]) -> list[Place]:
    known = {need.id for blueprint in blueprints for need in blueprint.needs}
    known = known | {f"{blueprint.slug}/{need.id}" for blueprint in blueprints for need in blueprint.needs}
    found = [place for need, places in sorted(trace.code.items()) if need not in known for place in places]
    found += [place for need, places in sorted(trace.tested.items()) if need not in known for place in places]
    found += [Place(proof.path, proof.line, proof.test) for need, items in sorted(trace.proofs.items())
              if need not in known for proof in items]
    return sorted(found, key=lambda place: (place.path, place.line))


__all__ = ["CACHE_FILE", "Place", "Proof", "TraceIndex", "drift", "file_digest", "index", "orphans", "scan_text",
           "snapshot"]
