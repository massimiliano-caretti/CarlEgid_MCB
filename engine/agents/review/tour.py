"""
GRK-02: the tour of a change, a view of the delivery report (engine/agents/review/delivery.py; agent.delivery_tour,
off by default: off, the report is exactly as before and nothing here runs).

The turn's diff (the repository sections of the report, engine/coding/workspace/repo_changes.py) is cut into groups a
reader can walk one at a time, all deterministic (no model call, nothing executed but read-only git):
  dependency   changed files linked to each other: one imports another (the import graphs of
               engine/coding/verification/impact.py, restricted to the changed files) or calls a name another one
               defines or changes in its hunks (a word match on the added lines); the file most depended on first
  files        the other changed files, by kind (code, tests, config, styles, docs, data, other) and folder
Each group lists its hunks (file, old and new line ranges, the enclosing definition), opens exactly their diff, and
lists the tests that cover its files (impact.tests_by_file: the file's own tests, the tests named after it or
importing it, the repository index's callers, plus the turn's own selection naming the file) with what the evidence
says of each (passed, failed, ran, stale, not run), and the static problems and review findings on its files.

The tour keeps, per git repository, the base commit (HEAD when the turn began: the reflog entry at or before the
turn's restore point) and the head (HEAD now and the identity of the work tree, proof.tree_id). A newer delivery of
the same chat that changes the same repository marks the earlier tours superseded and says by which (supersede).

Shape (report["tour"]):
{ "id", "created_at", "truncated",
  "repos": [{"root", "name", "prefix", "git", "base", "head", "tree"}],
  "groups": [{"id": "g1", "kind": "dependency" | "files", "file_kind", "folder", "anchor", "files": [...],
              "links": [{"from", "to", "via": "import" | "call", "name"}],
              "hunks": [{"file", "old": [start, count], "new": [start, count], "added", "removed", "symbol"}],
              "added", "removed", "diff", "truncated", "tests": [{"test", "reason", "status"}], "more_tests",
              "checks": [{"kind": "static" | "finding", "file", "line", "text"}]}],
  "superseded_by": None | {"id", "head", "at"}, "supersedes": [tour id] }
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path, PurePosixPath

from engine.core.ids import new_id
from engine.core.service_views import ConversationStorage, PermissionsSandbox, SettingsView, TurnReview

logger = logging.getLogger(__name__)

MAX_GROUPS = 24
MAX_GROUP_HUNKS = 40
MAX_GROUP_DIFF = 20_000
MAX_TESTS = 12
MAX_CHECKS = 8
MAX_LINKS = 12
MIN_NAME = 4                                    # shorter names match too much to be a call link
COMMON_NAMES = {"main", "init", "self", "test", "data", "name", "value", "setup", "__init__", "args", "kwargs",
                "this", "true", "false", "none", "null", "return", "async", "await", "const", "function"}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DEFINITION = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function\s*\*?|fn|func)\s+"
                        r"([A-Za-z_$][\w$]*)")
ARROW = re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\(|function\b|\w+\s*=>)")
KIND_ORDER = ("code", "tests", "config", "styles", "docs", "data", "other")
CODE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".go", ".rs", ".java", ".rb",
                 ".sh", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".kt", ".swift", ".php", ".html", ".vue", ".svelte"}
CONFIG_SUFFIXES = {".toml", ".ini", ".cfg", ".yaml", ".yml", ".env", ".lock"}
STATUS_RANK = {"failed": 0, "ran": 1, "stale": 2, "not_run": 3, "passed": 4}


def enabled(services: SettingsView | None) -> bool:
    """agent.delivery_tour (False, or no settings at all: no tour, nothing runs)."""
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return bool(getattr(agent, "delivery_tour", False))


# --------------------------------------------------------------------------- #
# The diff: files and hunks
# --------------------------------------------------------------------------- #

def _strip(name: str) -> str:
    name = name.split("\t")[0].strip()
    return name[2:] if name[:2] in ("a/", "b/") else name


def parse_diff(diff: str) -> list[dict]:
    """[{"path", "head": [the --- / +++ lines], "hunks": [{"old", "new", "lines": [the @@ line and its body]}]}]."""
    files: list[dict] = []
    current: dict | None = None
    lines = diff.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ "):
            before, after = _strip(line[4:]), _strip(lines[index + 1][4:])
            current = {"path": after if after != "/dev/null" else before, "head": [line, lines[index + 1]], "hunks": []}
            files.append(current)
            index += 2
            continue
        match = HUNK.match(line)
        if match and current is not None:
            old_count = int(match.group(2)) if match.group(2) is not None else 1
            new_count = int(match.group(4)) if match.group(4) is not None else 1
            current["hunks"].append({"old": [int(match.group(1)), old_count], "new": [int(match.group(3)), new_count],
                                     "lines": [line]})
        elif current is not None and current["hunks"] and not line.startswith("… (diff cut)"):
            current["hunks"][-1]["lines"].append(line)
        index += 1
    return files


def _definitions(texts) -> set[str]:
    names = set()
    for text in texts:
        match = DEFINITION.match(text) or ARROW.match(text)
        if match and len(match.group(1)) >= MIN_NAME and match.group(1).lower() not in COMMON_NAMES:
            names.add(match.group(1))
    return names


def _enclosing(content: list[str], line: int) -> str:
    """The nearest definition at or above `line` (1-based) of the new file; "" when none."""
    for number in range(min(line, len(content)) - 1, -1, -1):
        match = DEFINITION.match(content[number]) or ARROW.match(content[number])
        if match:
            return match.group(1)
    return ""


def _first_change(hunk: dict) -> int:
    """The new-file line of the hunk's first added or removed line."""
    line = hunk["new"][0]
    for text in hunk["lines"][1:]:
        if text.startswith(("+", "-")):
            return max(1, line)
        line += 1
    return max(1, hunk["new"][0])


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    except OSError:
        return []


# --------------------------------------------------------------------------- #
# Kinds, links and groups
# --------------------------------------------------------------------------- #

def file_kind(path: str) -> str:
    from engine.coding.verification.impact import FULL_SUITE_FILES, is_test_file

    pure = PurePosixPath(path)
    name, suffix = pure.name.lower(), pure.suffix.lower()
    if is_test_file(path) or {"tests", "test", "__tests__"} & set(pure.parts[:-1]):
        return "tests"
    if pure.name in FULL_SUITE_FILES or suffix in CONFIG_SUFFIXES or name.startswith(("dockerfile", "makefile")):
        return "config"
    if suffix in (".css", ".scss", ".sass", ".less"):
        return "styles"
    if suffix in (".md", ".rst", ".txt", ".adoc"):
        return "docs"
    if suffix in (".json", ".csv", ".tsv", ".xml", ".sql"):
        return "data"
    return "code" if suffix in CODE_SUFFIXES else "other"


def _import_links(base: Path, names: list[str]) -> list[tuple[str, str]]:
    """(importer, imported) among the changed files of one section (Python and JS/TS)."""
    from engine.coding.verification.impact import JS_SUFFIXES, js_reverse_graph, python_reverse_graph

    present = [name for name in names if (base / name).is_file()]
    links = []
    for graph in (python_reverse_graph(base, [n for n in present if n.endswith(".py")]),
                  js_reverse_graph(base, [n for n in present if PurePosixPath(n).suffix in JS_SUFFIXES])):
        links += [(importer, target) for target, importers in graph.items() for importer in sorted(importers)]
    return links


def _call_links(files: list[dict]) -> list[tuple[str, str, str]]:
    """(caller, defining file, name): an added line of one changed file names a definition another one changed."""
    links = []
    for row in files:
        added = "\n".join(text[1:] for hunk in row["hunks"] for text in hunk["lines"][1:] if text.startswith("+"))
        if not added:
            continue
        for other in files:
            if other["key"] == row["key"] or other["section"] != row["section"]:
                continue
            names = other["defines"]
            called = sorted(name for name in names - row["defines"] if re.search(rf"\b{re.escape(name)}\s*\(", added))
            if called:
                links.append((row["key"], other["key"], called[0]))
    return links


def _components(keys: list[str], edges: list[tuple[str, str]]) -> list[list[str]]:
    parent = {key: key for key in keys}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    groups: dict[str, list[str]] = {}
    for key in keys:
        groups.setdefault(find(key), []).append(key)
    return list(groups.values())


def _folder(keys: list[str]) -> str:
    parents = [str(PurePosixPath(key).parent) for key in keys]
    try:
        common = os.path.commonpath(parents) if parents else ""
    except ValueError:
        common = ""
    return "" if common in (".", "/") else common


# --------------------------------------------------------------------------- #
# Tests and checks of a group
# --------------------------------------------------------------------------- #

def test_status(test: str, evidence) -> str:
    """What the turn's evidence says of one test file: passed | failed | ran (outcome not told) | stale | not_run."""
    selected = set(getattr(evidence, "test_selection", None) or {})
    runs = list(getattr(evidence, "test_runs", None) or [])
    for run in reversed([r for r in runs if r.after_last_edit]):
        if any(test in str(item) for item in run.failing):
            return "failed"
        if run.full_suite or test in selected:
            return "passed" if run.ok else "ran"
    if any(r.full_suite or test in selected for r in runs if not r.after_last_edit):
        return "stale"
    return "not_run"


def _group_tests(keys: list[str], covering: dict[str, dict[str, str]], evidence) -> tuple[list[dict], int]:
    chosen: dict[str, str] = {}
    for key in keys:
        for test, reason in covering.get(key, {}).items():
            chosen.setdefault(test, reason)
    for test, reason in (getattr(evidence, "test_selection", None) or {}).items():
        if any(re.search(rf"(^|[\s(]){re.escape(key)}($|[\s),])", str(reason)) for key in keys):
            chosen.setdefault(str(test), str(reason))         # the turn's own selection naming one of the files
    rows = [{"test": test, "reason": reason, "status": test_status(test, evidence)} for test, reason in chosen.items()]
    rows.sort(key=lambda row: (STATUS_RANK.get(row["status"], 9), row["test"]))
    return rows[:MAX_TESTS], max(0, len(rows) - MAX_TESTS)


def _same_file(cited: str, key: str) -> bool:
    cited = str(cited or "").replace("\\", "/")
    return bool(cited) and (cited == key or cited.endswith("/" + key))


def _group_checks(keys: list[str], evidence, findings: list) -> list[dict]:
    rows = []
    for problem in (getattr(evidence, "static", None) or {}).get("problems") or []:
        if isinstance(problem, dict) and any(_same_file(problem.get("file"), key) for key in keys):
            rows.append({"kind": "static", "file": str(problem.get("file") or ""), "line": problem.get("line"),
                         "text": " ".join(str(problem.get(part) or "") for part in ("tool", "code", "message")).strip()})
    for finding in findings:
        if any(_same_file(getattr(finding, "file", ""), key) for key in keys):
            rows.append({"kind": "finding", "file": str(finding.file), "line": getattr(finding, "line", None),
                         "text": finding.as_line()[:300]})
    return rows[:MAX_CHECKS]


# --------------------------------------------------------------------------- #
# Commits
# --------------------------------------------------------------------------- #

def commits(root: Path, started: float | None) -> dict:
    """{"base": HEAD when the turn began ("" unknown), "head": HEAD now, "tree": the work tree's identity}."""
    from engine.coding.verification.proof import tree_id
    from engine.integrations.forge.workflow import git

    code, out = git(root, "rev-parse", "--verify", "--quiet", "HEAD", timeout=10)
    head = out.strip() if code == 0 else ""
    base = head if started is None else ""
    if started is not None and head:
        code, log = git(root, "reflog", "show", "--date=unix", "--format=%H %gd", "-n", "200", "HEAD", timeout=10)
        for line in log.splitlines() if code == 0 else []:
            match = re.match(r"^([0-9a-f]{7,64}) \S*@\{(\d+)\}$", line.strip())
            if match and int(match.group(2)) <= started:
                base = match.group(1)
                break
    return {"base": base, "head": head, "tree": tree_id(root) if head else ""}


def _started(services: PermissionsSandbox, conversation_id: str, checkpoint: int | None) -> float | None:
    """When the turn began: its restore point's creation time (None when unknown)."""
    try:
        points = services.checkpoints.list(conversation_id) if getattr(services, "checkpoints", None) else []
        point = next((p for p in points if p["id"] == checkpoint), None) or (points[0] if points else None)
        return datetime.fromisoformat(point["created_at"]).timestamp() if point and point.get("created_at") else None
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# The tour
# --------------------------------------------------------------------------- #

def build(repos: list[dict], project_root: Path | None, evidence=None, findings: list | None = None,
          started: float | None = None) -> dict:
    """The tour of the report's repository sections (git and file reads: call it off the event loop)."""
    from engine.coding.verification.impact import tests_by_file

    files: list[dict] = []
    links: list[dict] = []
    covering: dict[str, dict[str, str]] = {}
    tour_repos = []
    truncated = False
    for section in repos or []:
        prefix = section.get("prefix") or ""
        base = Path(prefix.rstrip("/")) if prefix else Path(project_root or section.get("root") or ".")
        truncated = truncated or bool(section.get("truncated"))
        state = commits(Path(section["root"]), started) if section.get("git") else {"base": "", "head": "", "tree": ""}
        tour_repos.append({"root": section.get("root"), "name": section.get("name"), "prefix": prefix,
                           "git": bool(section.get("git")), **state})
        parsed = parse_diff(section.get("diff") or "")
        names = list(dict.fromkeys([*(row["path"] for row in parsed), *(section.get("files") or [])]))
        by_path = {row["path"]: row for row in parsed}
        for name in names:
            row = by_path.get(name) or {"path": name, "head": [], "hunks": []}
            content = _read_lines(base / name)
            changed = [text[1:] for hunk in row["hunks"] for text in hunk["lines"][1:] if text[:1] in "+-"]
            symbols = [_enclosing(content, _first_change(hunk)) for hunk in row["hunks"]]
            files.append({"key": prefix + name, "name": name, "section": section.get("root"), "head": row["head"],
                          "hunks": row["hunks"], "symbols": symbols,
                          "defines": _definitions(changed) | {s for s in symbols if len(s) >= MIN_NAME
                                                              and s.lower() not in COMMON_NAMES}})
        links += [{"from": prefix + a, "to": prefix + b, "via": "import", "name": ""}
                  for a, b in _import_links(base, names)]
        try:
            covering.update({prefix + name: {prefix + test: reason for test, reason in tests.items()}
                             for name, tests in tests_by_file(base, names).items()})
        except Exception as exc:                          # the tests are an extra of the tour, never its failure
            logger.debug("Tests of the tour not mapped: %s", exc)
    seen = {(link["from"], link["to"]) for link in links}
    links += [{"from": a, "to": b, "via": "call", "name": name} for a, b, name in _call_links(files)
              if (a, b) not in seen and (b, a) not in seen]
    keys = [row["key"] for row in files]
    incoming = Counter(link["to"] for link in links)
    groups = []
    singles: dict[tuple[str, str], list[str]] = {}
    for component in _components(keys, [(link["from"], link["to"]) for link in links]):
        if len(component) > 1:
            groups.append(("dependency", sorted(component, key=lambda key: (-incoming[key], key))))
        else:
            kind = file_kind(component[0])
            singles.setdefault((kind, str(PurePosixPath(component[0]).parent)), []).append(component[0])
    groups.sort(key=lambda item: (-len(item[1]), item[1][0]))
    groups += [("files", sorted(members)) for _, members in sorted(singles.items(), key=lambda item: (
        KIND_ORDER.index(item[0][0]), item[0][1]))]
    rows = {row["key"]: row for row in files}
    tour_groups = [_group(index, kind, members, rows, links, covering, evidence, list(findings or []))
                   for index, (kind, members) in enumerate(groups[:MAX_GROUPS], start=1)]
    return {"id": f"tour-{new_id()}", "created_at": datetime.now().isoformat(timespec="seconds"),
            "truncated": truncated or len(groups) > MAX_GROUPS, "repos": tour_repos, "groups": tour_groups,
            "superseded_by": None, "supersedes": []}


def _group(index: int, kind: str, members: list[str], rows: dict, links: list[dict], covering: dict, evidence,
           findings: list) -> dict:
    hunks, parts, size, cut = [], [], 0, False
    for key in members:
        row = rows[key]
        body = [line for hunk in row["hunks"] for line in hunk["lines"]]
        for hunk, symbol in zip(row["hunks"], row["symbols"]):
            if len(hunks) >= MAX_GROUP_HUNKS:
                cut = True
                break
            texts = hunk["lines"][1:]
            hunks.append({"file": key, "old": hunk["old"], "new": hunk["new"], "symbol": symbol,
                          "added": sum(1 for t in texts if t.startswith("+")),
                          "removed": sum(1 for t in texts if t.startswith("-"))})
        text = "\n".join([*row["head"], *body])
        if text and size + len(text) <= MAX_GROUP_DIFF:
            parts.append(text)
            size += len(text) + 1
        elif text:
            cut = True
    kinds = Counter(file_kind(key) for key in members)
    file_kind_of = sorted(kinds, key=lambda k: (-kinds[k], KIND_ORDER.index(k)))[0]
    tests, more = _group_tests(members, covering, evidence)
    inside = set(members)
    return {"id": f"g{index}", "kind": kind, "file_kind": file_kind_of, "folder": _folder(members),
            "anchor": members[0], "files": members,
            "links": [link for link in links if link["from"] in inside and link["to"] in inside][:MAX_LINKS],
            "hunks": hunks, "added": sum(h["added"] for h in hunks), "removed": sum(h["removed"] for h in hunks),
            "diff": "\n".join(parts), "truncated": cut, "tests": tests, "more_tests": more,
            "checks": _group_checks(members, evidence, findings)}


def supersede(services: ConversationStorage, conversation_id: str, tour: dict) -> list[str]:
    """
    Marks the earlier tours of the chat that cover one of the same repositories as superseded by `tour` (stored with
    their messages, so a reload shows it); returns their ids (the new card names them: the open page marks them).
    """
    roots = {repo.get("root") for repo in tour.get("repos") or []}
    head = next((repo.get("head") for repo in tour.get("repos") or [] if repo.get("head")), "")
    done: list[str] = []
    for message in services.conversations.list_messages(conversation_id):
        attachments = message.get("attachments") or []
        changed = False
        for card in attachments:
            old = card.get("tour") if isinstance(card, dict) and card.get("kind") == "delivery_report" else None
            if not isinstance(old, dict) or old.get("superseded_by") or old.get("id") == tour["id"]:
                continue
            if roots & {repo.get("root") for repo in old.get("repos") or []}:
                old["superseded_by"] = {"id": tour["id"], "head": head, "at": tour["created_at"]}
                done.append(str(old.get("id")))
                changed = True
        if changed:
            services.conversations.set_attachments(message["id"], attachments)
    return done


async def attach(services: TurnReview, loop, context, report: dict, recorder=None) -> None:
    """Adds report["tour"] (built off the loop) and supersedes the chat's earlier tours. Never raises."""
    try:
        from engine.agents.review.evidence_port import collect_evidence

        review = getattr(loop, "turn_review", None)
        evidence = getattr(review, "evidence", None) or collect_evidence(loop)
        checkpoint = ((getattr(recorder, "_extra", None) or {}).get("checkpoint") or {}).get("id")
        started = _started(services, context.conversation_id, checkpoint)
        root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
        tour = await asyncio.to_thread(build, report.get("repos") or [], Path(root) if root else None, evidence,
                                       list(getattr(review, "findings", None) or []), started)
        tour["supersedes"] = supersede(services, context.conversation_id, tour)
        report["tour"] = tour
    except Exception as exc:                          # the tour is an extra of an extra: the report stays
        logger.warning("Tour of the change not built: %s", exc, exc_info=True)


__all__ = ["attach", "build", "commits", "enabled", "file_kind", "parse_diff", "supersede", "test_status"]
