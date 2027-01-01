"""
Repository understanding learned from the user's own projects (LAB-4, EV26-07): the fix records.

Every VERIFIED fix of a coding turn (its entry in data/solution_costs.json is "accepted": a change whose last test run
passed; engine/agents/runs/solution_cost.py) records which files and symbols were really the right ones, beside the
localization ranking the turn started from:

  files      the existing, non-test code files the fix changed (paths relative to the project root, as the project
             names them), each with the symbols its changed lines fall in (the innermost function / method / class of
             each changed line, from the turn's original contents: the restore point; "symbols_known" false without
             them). A file the turn created is left out: no ranking can find it
  ranking    the files shown (the order the turn saw), the pool of ranked candidates with each one's score per signal
             kind ("s") and the factor of a file the request protects ("f"), the symbols picked, whether learned weights
             ranked it (engine/coding/analysis/localization/learned.py reads these)
  links      constraints and decisions linked to those files and symbols: a file the request says not to change
             (constraint), the turn's root-cause / abandoned-approach / plan lines that name a file or a symbol of the
             fix (engine/agents/virtual_context/decisions.py extract, secrets redacted), the failing tests the fix made
             pass (check)
  set        development or unseen (EV-9's sets, engine/agents/lab/case_sets.py): one fix in HELD_OUT_EVERY, chosen by a
             hash of the project and the run, is held out: never used to learn, only to measure

A fix counts only while it is verified BY CODE: a record whose ledger entry was later amended (regenerated, undone) or
reopened (EV-7, engine/agents/runs/delivery_outcome.py) is marked not verified and never counted again; an "unknown"
outcome after delivery changes nothing (the code verified it); a thumbs up never makes anything verified.

Where: <data_dir>/lab/<user>/repo_understanding/<project key>.json, per user and per project, never across users. The
project key is a hash of the repository's first commit (the same project after its folder is renamed or moved, on any
branch), else of its resolved folder. Each file: {format, project {key, kind, root}, state {revision, tree, origins},
records [...], fitted {...}}, the newest MAX_RECORDS records kept.

Refresh (the records survive a rename, a branch change and local edits): the paths of every record are valid for
`state` (the commit and the working-tree hash when they were last refreshed). When either differs, the renames from
that commit to the working tree (git's rename detection, plus a moved file git has not been told about: same content)
map every path of every record, `origins` keeping the paths renamed in the working tree only so a later commit, branch
change or undone move maps them again; each file's presence and each symbol's presence and line are read again. A file
missing on this branch stays in the record (present: false) and is found again on the branch that has it.

Recording is always on: it runs at the end of an accepted coding turn only, off the event loop, nothing reaches a
model and nothing changes in the turn. A temporary chat's turn is never recorded (post_turn measures nothing there).
"""

from __future__ import annotations

import difflib
import hashlib
import logging
import threading
import time
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

FOLDER = "repo_understanding"
FORMAT = 1
MAX_RECORDS = 300                   # per project, the newest kept
HELD_OUT_EVERY = 4                  # one fix in four is held out (the "unseen" set)
GIT_TIMEOUT_S = 5.0
MAX_LINKS, LINK_CHARS, MAX_CHECKS = 12, 200, 8
MAX_UNTRACKED_HASHED = 300          # unstaged moves: untracked files compared by content at most
MAX_DELETED_MATCHED = 50
PARSE_MAX_BYTES = 400_000
SYMBOL_KINDS_SKIPPED = ("const", "module", "impl")
VERIFIED, NOT_VERIFIED = True, False

_lock = threading.Lock()            # one writer at a time (turn ends, the learned weights of a turn)
_keys: dict[str, tuple[str, str]] = {}


# --------------------------------------------------------------------------- #
# Git (bounded, the repository's own config never runs programs: git_safety)
# --------------------------------------------------------------------------- #

def _git(root: Path, *args: str) -> str | None:
    from engine.coding.repo_index.gitinfo import _git as run

    return run(root, *args, timeout=GIT_TIMEOUT_S)


def _is_repo(root: Path) -> bool:
    return (root / ".git").exists() and _git(root, "rev-parse", "--verify", "-q", "HEAD") is not None


def project_key(root: Path) -> tuple[str, str]:
    """(key, kind): a hash of the repository's first commit ("git"), else of the resolved folder ("folder")."""
    resolved = str(Path(root).resolve())
    cached = _keys.get(resolved)
    if cached is not None:
        return cached
    first = ""
    if _is_repo(Path(resolved)):
        roots = (_git(Path(resolved), "rev-list", "--max-parents=0", "HEAD") or "").split()
        first = sorted(roots)[0] if roots else ""
    found = (hashlib.sha256(f"git:{first}".encode()).hexdigest()[:16], "git") if first else (
        hashlib.sha256(f"folder:{resolved}".encode()).hexdigest()[:16], "folder")
    _keys[resolved] = found
    return found


def file_for(data_dir: Path | str, user_id: str | None, root: Path) -> Path:
    from engine.agents.lab.lab_files import LabFiles

    return LabFiles(data_dir, user_id).folder / FOLDER / f"{project_key(root)[0]}.json"


def _stat_line(root: Path, relative: str) -> str:
    try:
        info = (root / relative).stat()
        return f"{relative}\0{info.st_size}\0{info.st_mtime_ns}"
    except OSError:
        return f"{relative}\0-"


def state_of(root: Path, paths: list[str] | tuple[str, ...] = ()) -> dict[str, str]:
    """{revision, tree}: the commit checked out and a hash of the working tree's changes (git status, with each listed
    file's size and time, so a further edit of a file already changed counts); outside git, a hash of `paths`."""
    root = Path(root)
    if _is_repo(root):
        revision = (_git(root, "rev-parse", "HEAD") or "").strip()
        status = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=normal") or ""
        listed = sorted({entry[3:] for entry in status.split("\0") if len(entry) > 3})
        lines = [status, *(_stat_line(root, path) for path in listed)]
    else:
        revision, lines = "", [_stat_line(root, path) for path in sorted(set(paths))]
    return {"revision": revision, "tree": hashlib.sha256("\n".join(lines).encode("utf-8", "replace")).hexdigest()[:16]}


def moves(root: Path, revision: str, wanted: set[str] | None = None) -> dict[str, str] | None:
    """{path at `revision`: path in the working tree} of the renamed files: git's rename detection (a `git mv`, a
    committed rename, another branch), then a tracked file deleted whose content an untracked file has (a plain move;
    only the `wanted` paths, at most MAX_DELETED_MATCHED). None when the revision is unknown (gone, another history)."""
    if not revision or _git(root, "cat-file", "-e", f"{revision}^{{commit}}") is None:
        return None
    found: dict[str, str] = {}
    deleted: list[str] = []
    parts = (_git(root, "diff", "-M", "--name-status", "-z", revision) or "").split("\0")
    index = 0
    while index < len(parts):
        status = parts[index]
        if status.startswith(("R", "C")) and index + 2 < len(parts):
            if status.startswith("R"):
                found[parts[index + 1]] = parts[index + 2]
            index += 3
            continue
        if status == "D" and index + 1 < len(parts):
            deleted.append(parts[index + 1])
        index += 2
    deleted = [path for path in deleted if wanted is None or path in wanted][:MAX_DELETED_MATCHED]
    listed = (_git(root, "ls-files", "--others", "--exclude-standard", "-z") or "").split("\0") if deleted else []
    untracked = foreign_dirs.outside_foreign(root, [p for p in listed if p])[:MAX_UNTRACKED_HASHED]   # no foreign
    if untracked:
        blobs = (_git(root, "hash-object", "--", *untracked) or "").split()
        by_blob = {blob: path for blob, path in zip(blobs, untracked)}
        for tree in dict.fromkeys((revision, "HEAD")):          # its content then, or as last committed
            for row in (_git(root, "ls-tree", "-z", tree, "--", *deleted) or "").split("\0"):
                meta, _, path = row.partition("\t")
                blob = meta.split()[2] if len(meta.split()) == 3 else ""
                if blob in by_blob and path in deleted:
                    found.setdefault(path, by_blob[blob])
    return found


# --------------------------------------------------------------------------- #
# The file of one user's project
# --------------------------------------------------------------------------- #

def load(path: Path) -> dict[str, Any]:
    from engine.agents.replay.records import read_json

    data = read_json(path) or {}
    if not isinstance(data.get("records"), list):
        data["records"] = []
    data["records"] = [r for r in data["records"] if isinstance(r, dict) and r.get("id")]
    data.setdefault("format", FORMAT)
    data.setdefault("state", {})
    return data


def save(path: Path, data: dict[str, Any]) -> None:
    from engine.agents.replay.records import write_json

    data["records"] = data["records"][-MAX_RECORDS:]
    write_json(path, data)


def _map_path(path: str, mapping: dict[str, str]) -> str:
    return mapping.get(path, path)


def _map_record(record: dict, mapping: dict[str, str]) -> None:
    for item in record.get("files") or []:
        item["path"] = _map_path(item.get("path", ""), mapping)
    ranking = record.get("ranking") or {}
    ranking["shown"] = [_map_path(p, mapping) for p in ranking.get("shown") or []]
    for candidate in ranking.get("candidates") or []:
        candidate["path"] = _map_path(candidate.get("path", ""), mapping)
    for symbol in ranking.get("symbols") or []:
        symbol["path"] = _map_path(symbol.get("path", ""), mapping)
    for link in record.get("links") or []:
        link["files"] = [_map_path(p, mapping) for p in link.get("files") or []]
        for symbol in link.get("symbols") or []:
            symbol["path"] = _map_path(symbol.get("path", ""), mapping)


def _symbols_in(root: Path, relative: str, cache: dict[str, dict[str, int] | None]) -> dict[str, int] | None:
    """{qualified name: line} of a file now (None when it cannot be read)."""
    if relative not in cache:
        cache[relative] = None
        try:
            path = root / relative
            if path.is_file() and path.stat().st_size <= PARSE_MAX_BYTES:
                cache[relative] = {s.qualname: s.line for s in _facts(relative, path.read_text("utf-8", "replace"))}
        except OSError:
            pass
    return cache[relative]


def _facts(relative: str, text: str) -> list:
    from engine.coding.repo_index import extractors

    return [s for s in extractors.extract(relative, text, use_tree_sitter=False).symbols
            if s.kind not in SYMBOL_KINDS_SKIPPED]


def refresh(data: dict[str, Any], root: Path) -> bool:
    """The records' paths, presence and symbols brought to the working tree now (module docstring). True when the state
    changed (the caller saves)."""
    root = Path(root)
    paths = sorted({f.get("path", "") for r in data["records"] for f in r.get("files") or []})
    now = state_of(root, paths)
    before = data.get("state") or {}
    if before.get("revision") == now["revision"] and before.get("tree") == now["tree"]:
        return False
    origins = dict(before.get("origins") or {})            # path in the working tree -> its path at the old revision
    mapping: dict[str, str] = {}
    if now["revision"]:
        renamed = moves(root, before.get("revision") or "", {origins.get(p, p) for p in paths})
        for path in paths if renamed is not None else ():           # an unknown commit: the paths stay as they are
            base = origins.get(path, path)
            target = renamed.get(base, base)
            if target != path:
                mapping[path] = target
        for record in data["records"]:
            _map_record(record, mapping)
        local = moves(root, now["revision"], set(paths) | set(mapping.values())) or {}
        now["origins"] = {new: old for old, new in local.items()}
    cache: dict[str, dict[str, int] | None] = {}
    for record in data["records"]:
        for item in record.get("files") or []:
            item["present"] = (root / item.get("path", "")).is_file()
            names = _symbols_in(root, item["path"], cache) if item["present"] else None
            for symbol in item.get("symbols") or []:
                symbol["present"] = bool(names) and symbol.get("name") in names
                if symbol["present"]:
                    symbol["line"] = names[symbol["name"]]
    data["state"] = now
    return True


# --------------------------------------------------------------------------- #
# Verified by code: the ledger's word (solution_costs.json, EV-7's outcome)
# --------------------------------------------------------------------------- #

def join_ledger(data: dict[str, Any], entries: list[dict]) -> bool:
    """A record whose ledger entry is no longer accepted (amended) or was reopened becomes not verified, for good.
    True when a record changed. A record whose entry left the ledger keeps its own mark."""
    from engine.agents.runs import delivery_outcome

    by_run = {e.get("run_id"): e for e in entries if e.get("run_id")}
    changed = False
    for record in data["records"]:
        entry = by_run.get(record.get("id"))
        if entry is None or record.get("verified") is not VERIFIED:
            continue
        why = ("amended: " + str(entry.get("amended") or "not accepted") if entry.get("outcome") != "accepted"
               else "reopened" if delivery_outcome.outcome_of(entry) == delivery_outcome.REOPENED else "")
        if why:
            record["verified"], record["why"] = NOT_VERIFIED, why
            changed = True
    return changed


def held_out(key: str, record_id: str) -> str:
    """development | unseen, fixed by a hash of the project and the run (EV-9's sets)."""
    from engine.agents.lab.case_sets import DEVELOPMENT, UNSEEN

    digest = int(hashlib.sha256(f"{key}:{record_id}".encode()).hexdigest()[:8], 16)
    return UNSEEN if digest % HELD_OUT_EVERY == 0 else DEVELOPMENT


# --------------------------------------------------------------------------- #
# A record from a finished turn
# --------------------------------------------------------------------------- #

def _relative(root: Path, path: Any) -> str | None:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except (OSError, ValueError, TypeError):
        return None


def code_file(relative: str) -> bool:
    from engine.coding.analysis.localization.frames import is_test_path
    from engine.coding.analysis.localization.model import CODE_SUFFIXES

    suffix = PurePosixPath(relative).suffix.lstrip(".").lower()
    return bool(suffix) and suffix in CODE_SUFFIXES.split("|") and not is_test_path(relative)


def changed_symbols(relative: str, original: str, current: str) -> list[dict]:
    """The innermost symbol of each changed line of the new text (a deletion counts at the line after it)."""
    changed: set[int] = set()
    matcher = difflib.SequenceMatcher(None, original.splitlines(), current.splitlines(), autojunk=False)
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed.update(range(j1 + 1, j2 + 1) if j2 > j1 else (j1 + 1, max(1, j1)))
    symbols = _facts(relative, current)
    found: dict[str, int] = {}
    for line in sorted(changed):
        around = [s for s in symbols if s.line <= line <= max(s.end_line, s.line)]
        if around:
            inner = min(around, key=lambda s: (max(s.end_line, s.line) - s.line, -s.line))
            found.setdefault(inner.qualname, inner.line)
    return [{"name": name, "line": line, "present": True} for name, line in found.items()]


def truth(root: Path, loop: Any) -> tuple[list[dict], bool]:
    """(files with their symbols, symbols known) of the turn's change: existing non-test code files only."""
    originals: dict = {}
    session = getattr(loop, "verification", None)
    if session is not None and hasattr(session, "originals"):
        try:
            originals = {Path(p).resolve(): text for p, text in session.originals().items()}
        except Exception as exc:
            logger.debug("Originals of the turn not read: %s", exc)
    files, known = [], bool(originals)
    for path in dict.fromkeys(Path(p).resolve() for p in getattr(loop, "modified_files", None) or []):
        relative = _relative(root, path)
        if not relative or not code_file(relative):
            continue
        if path in originals and originals[path] is None:
            continue                                         # created by the turn: nothing could rank it
        present = path.is_file()
        symbols: list[dict] = []
        if path in originals and present:
            try:
                symbols = changed_symbols(relative, originals[path], path.read_text("utf-8", "replace"))
            except OSError:
                pass
        files.append({"path": relative, "present": present, "symbols": symbols})
    return files, known


def ranking_of(localization: Any) -> dict | None:
    """What the turn's localization ranked (None when the turn had none)."""
    if localization is None:
        return None
    signals = dict(getattr(localization, "signals", None) or {})
    factors = dict(getattr(localization, "factors", None) or {})
    pool = [c.path for c in (getattr(localization, "pool", None) or localization.files)]
    paths = list(dict.fromkeys([*pool, *signals]))
    return {"shown": [c.path for c in localization.files],
            "candidates": [{"path": p, "s": {k: round(v, 4) for k, v in (signals.get(p) or {}).items()},
                            **({"f": factors[p]} if p in factors else {})} for p in paths],
            "symbols": [{"path": s.path, "name": s.name} for s in localization.symbols],
            "sources": list(localization.sources), "learned": "learned" in localization.sources}


def links_of(root: Path, files: list[dict], messages: list[dict], events: list[dict]) -> list[dict]:
    """Constraints, decisions and checks of the turn linked to the fix's files and symbols."""
    from engine.agents.modes.requirements import protected_files, split_sentences
    from engine.agents.runs.delivery_outcome import failures_of
    from engine.agents.virtual_context import decisions

    turn = messages[max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0):]
    request = decisions._user_text(turn[0]) if turn and turn[0].get("role") == "user" else ""
    paths = [f["path"] for f in files]
    symbols = [{"path": f["path"], "name": s["name"]} for f in files for s in f.get("symbols") or []]
    links: list[dict] = []

    def text(value: str) -> str:
        return decisions._redacted(" ".join(str(value).split()))[:LINK_CHARS]

    for sentence in split_sentences(request):
        kept = [rel for raw in protected_files(sentence) if (rel := _relative(root, root / raw)) and (root / rel).is_file()]
        if kept:
            links.append({"kind": "constraint", "what": "protected", "text": text(sentence), "files": kept, "symbols": []})
    for item in decisions.extract(turn):
        if item.kind in ("user", "rule"):
            continue
        named = [p for p in paths if p in item.text or PurePosixPath(p).name in item.text]
        named_symbols = [s for s in symbols if s["name"].split(".")[-1] in item.text.replace("(", " ").split()]
        if named or named_symbols:
            links.append({"kind": "decision", "what": item.kind, "text": text(item.text),
                          "files": named or sorted({s["path"] for s in named_symbols}), "symbols": named_symbols})
    tests = [f[5:] for f in failures_of(events) if f.startswith("test:")][:MAX_CHECKS]
    links += [{"kind": "check", "what": "test", "text": text(test), "files": list(paths), "symbols": []}
              for test in tests if paths]
    return links[:MAX_LINKS]


def record_turn(services: "ConversationStorage", user_id: str | None, loop: Any, entry: dict | None, recorder: Any = None) -> dict | None:
    """The record of an accepted coding turn, added to its project's file (module docstring). Never raises."""
    try:
        if not entry or entry.get("outcome") != "accepted" or not entry.get("run_id"):
            return None
        context = getattr(loop, "_ctx", None)
        folder = getattr(context, "project_root", None)
        if not folder:
            return None
        root = Path(folder).resolve()
        files, known = truth(root, loop)
        if not files:
            return None
        store = getattr(recorder, "store", None)
        run_id = str(entry["run_id"])
        events = store.events(run_id) if store is not None and hasattr(store, "events") else []
        messages = []
        conversation_id = getattr(context, "conversation_id", None)
        if conversation_id and getattr(services, "conversations", None) is not None:
            messages = services.conversations.list_messages(conversation_id) or []
        key, kind = project_key(root)
        record = {"id": run_id, "at": entry.get("at") or round(time.time(), 1), "set": held_out(key, run_id),
                  "verified": VERIFIED, "kind": entry.get("kind") or "", "files": files, "symbols_known": known,
                  "ranking": ranking_of(getattr(loop, "localization", None)),
                  "links": links_of(root, files, messages, events)}
        path = file_for(services.settings.paths.data_dir, user_id, root)
        with _lock:
            data = load(path)
            refresh(data, root)                     # the older records follow the tree before this one joins them
            data["project"] = {"key": key, "kind": kind, "root": str(root)}
            data["records"] = [r for r in data["records"] if r.get("id") != run_id] + [record]
            if not data["state"].get("revision"):     # outside git the tree hash covers the records' files
                data["state"]["tree"] = state_of(root, sorted({f["path"] for r in data["records"] for f in r["files"]}))["tree"]
            save(path, data)
        return record
    except Exception as exc:
        logger.debug("Fix record not written: %s", exc, exc_info=True)
        return None
