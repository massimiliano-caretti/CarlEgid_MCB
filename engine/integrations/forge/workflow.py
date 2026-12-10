"""
The pieces of the issue -> branch -> commits -> PR -> CI flow that need no forge: pure functions over git data.

  branch_name()        branch from the issue / task with a configurable template ({type}/{issue}-{slug})
  plan_commits()       changed files grouped by area into small logical conventional commits
  secret_hits()        secrets in the lines a commit would ADD (security_gate.scan_secrets): they block it
  add_changelog_entry  Keep a Changelog: the entry under ## [Unreleased] / ### <Section>
  tests_evidence()     what the verification recorded (current turn, else the latest delivery report) - never claims
  pr_body()            the PR/MR description: summary, linked issue, changes, tests with outcomes, the
                       evidence tied to the proposed commit (commit_evidence.py), risks
"""

from __future__ import annotations

import re
import subprocess
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from engine.core.service_views import ConversationStorage

DEFAULT_BRANCH_TEMPLATE = "{type}/{issue}-{slug}"
COMMIT_TYPES = ("feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert")
CONVENTIONAL = re.compile(r"^(" + "|".join(COMMIT_TYPES) + r")(\([\w$.\-/ ]{1,40}\))?!?: \S.{0,99}$")
BRANCH_OK = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
TYPE_FROM_LABELS = {"bug": "fix", "fix": "fix", "regression": "fix", "defect": "fix", "crash": "fix",
                    "enhancement": "feat", "feature": "feat", "feature request": "feat", "documentation": "docs",
                    "docs": "docs", "chore": "chore", "refactor": "refactor", "refactoring": "refactor", "test": "test",
                    "tests": "test", "ci": "ci", "performance": "perf", "perf": "perf", "security": "fix",
                    "dependencies": "build"}
CONTAINER_DIRS = {"src", "lib", "libs", "app", "apps", "pkg", "packages", "internal", "cmd", "source", "modules"}
TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs", "testing"}
DOC_SUFFIXES = {".md", ".rst", ".adoc", ".txt"}
BUILD_FILES = {"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "requirements-dev.txt", "Pipfile", "Pipfile.lock",
               "poetry.lock", "uv.lock", "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.toml",
               "Cargo.lock", "go.mod", "go.sum", "Gemfile", "Gemfile.lock", "composer.json", "composer.lock", "Makefile",
               "Dockerfile", "tox.ini", "noxfile.py", "MANIFEST.in"}
CHANGELOG_NAMES = ("CHANGELOG.md", "Changelog.md", "changelog.md", "CHANGES.md", "HISTORY.md")
CHANGELOG_SECTIONS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
SECTION_FOR_TYPE = {"feat": "Added", "fix": "Fixed", "perf": "Changed", "refactor": "Changed", "docs": "Changed",
                    "build": "Changed", "security": "Security"}


# --------------------------------------------------------------------------- #
# Branch names
# --------------------------------------------------------------------------- #

def slugify(text: str, max_len: int = 40) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    words = re.findall(r"[a-z0-9]+", ascii_text.lower())
    slug = ""
    for word in words:
        candidate = f"{slug}-{word}" if slug else word
        if len(candidate) > max_len:
            break
        slug = candidate
    return slug or (words[0][:max_len] if words else "")


def type_from_labels(labels: list[str], default: str = "fix") -> str:
    for label in labels or []:
        found = TYPE_FROM_LABELS.get(str(label).strip().lower())
        if found:
            return found
    return default


def branch_name(template: str, kind: str, issue: str | int | None, title: str, user: str = "") -> str:
    """Branch from the template; empty placeholders (no issue) leave no dangling separators."""
    template = (template or DEFAULT_BRANCH_TEMPLATE).strip()
    kind = kind if kind in COMMIT_TYPES else "feat"
    values = {"type": kind, "issue": str(issue or "").lstrip("#"), "slug": slugify(title) or "change",
              "user": slugify(user, 20)}
    try:
        raw = template.format(**values)
    except (KeyError, IndexError, ValueError):
        raw = DEFAULT_BRANCH_TEMPLATE.format(**values)
    segments = []
    for segment in raw.split("/"):
        segment = re.sub(r"[^A-Za-z0-9._-]+", "-", segment)
        segment = re.sub(r"([-_.])[-_.]+", r"\1", segment).strip("-_.")
        if segment:
            segments.append(segment)
    name = "/".join(segments)[:120].rstrip("-_./")
    if name.endswith(".lock") or ".." in name or not BRANCH_OK.match(name or "-"):
        name = f"{kind}/{values['slug']}"
    return name


def valid_branch(name: str) -> bool:
    return bool(BRANCH_OK.match(name or "")) and not name.startswith(("-", "/")) and ".." not in name \
        and not name.endswith((".lock", "/", ".")) and "//" not in name and "@{" not in name


# --------------------------------------------------------------------------- #
# Commits
# --------------------------------------------------------------------------- #

def conventional(kind: str, scope: str, subject: str, breaking: bool = False) -> str:
    kind = kind if kind in COMMIT_TYPES else "chore"
    subject = " ".join(str(subject or "").split()).rstrip(".")
    subject = subject[:1].lower() + subject[1:] if subject[:2].isalpha() and not subject[:2].isupper() else subject
    scope = re.sub(r"[^\w$.\-/ ]", "", scope or "")[:40].strip()
    head = f"{kind}({scope})" if scope else kind
    return f"{head}{'!' if breaking else ''}: {subject or 'update'}"[:110]


def is_conventional(message: str) -> bool:
    return bool(CONVENTIONAL.match((message or "").splitlines()[0] if message else ""))


@dataclass
class ChangedFile:
    path: str
    status: str = "M"              # M A D R ? (untracked)
    added: int = 0
    removed: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def classify(path: str) -> str:
    """docs | ci | build | changelog | test | code"""
    p = Path(path)
    name = p.name
    if name in CHANGELOG_NAMES or name.upper().startswith("CHANGELOG"):
        return "changelog"
    if p.parts[:1] in ((".github",), (".gitlab",), (".circleci",)) or name in (".gitlab-ci.yml", ".travis.yml",
                                                                             "azure-pipelines.yml", "Jenkinsfile"):
        return "ci"
    if name in BUILD_FILES or re.match(r"requirements[\w.-]*\.txt$", name):
        return "build"
    if any(part in TEST_DIRS for part in p.parts[:-1]) or re.match(r"(test_.+\.py|.+_test\.(py|go)|.+\.(test|spec)\.\w+)$", name):
        return "test"
    if p.suffix.lower() in DOC_SUFFIXES and (p.parts[0] in ("docs", "doc") or len(p.parts) == 1):
        return "docs"
    if p.parts[:1] in (("docs",), ("doc",)):
        return "docs"
    return "code"


def area_of(path: str) -> str:
    parts = Path(path).parts
    if len(parts) == 1:
        return Path(parts[0]).stem
    if parts[0] in CONTAINER_DIRS and len(parts) > 2:
        return parts[1]
    if parts[0] in CONTAINER_DIRS:
        return Path(parts[1]).stem
    return parts[0]


def _test_subject(path: str) -> str:
    name = Path(path).stem
    for pattern in (r"^test_(.+)$", r"^(.+)_test$", r"^(.+)\.(test|spec)$"):
        match = re.match(pattern, name)
        if match:
            return match.group(1)
    return name


def plan_commits(files: list[ChangedFile], kind: str = "fix", subject: str = "", scope: str = "") -> list[dict]:
    """
    Small logical commits: one per area of code (its tests and the changelog go with it), docs, CI and build
    files apart. A change confined to one area is ONE commit.
    """
    groups: dict[str, dict] = {}
    order: list[str] = []

    def group(key: str, gkind: str, gscope: str) -> dict:
        if key not in groups:
            groups[key] = {"type": gkind, "scope": gscope, "files": [], "lines": 0}
            order.append(key)
        return groups[key]

    code_stems: dict[str, str] = {}
    for item in files:
        if classify(item.path) == "code":
            code_stems[Path(item.path).stem] = area_of(item.path)
    deferred_tests, changelogs = [], []
    for item in files:
        category = classify(item.path)
        size = item.added + item.removed
        if category == "code":
            target = group(f"code:{area_of(item.path)}", kind, area_of(item.path))
        elif category == "test":
            deferred_tests.append(item)
            continue
        elif category == "changelog":
            changelogs.append(item)
            continue
        elif category == "docs":
            target = group("docs", "docs", "")
        elif category == "ci":
            target = group("ci", "ci", "")
        else:
            target = group("build", "build", "")
        target["files"].append(item.path)
        target["lines"] += size
    code_keys = [k for k in order if k.startswith("code:")]
    for item in deferred_tests:
        area = code_stems.get(_test_subject(item.path))
        if area and f"code:{area}" in groups:
            key = f"code:{area}"
        elif len(code_keys) == 1:
            key = code_keys[0]
        else:
            key = "tests"
            group(key, "test", "")
        groups[key]["files"].append(item.path)
        groups[key]["lines"] += item.added + item.removed
    primary = max(code_keys, key=lambda k: groups[k]["lines"]) if code_keys else (order[0] if order else None)
    if changelogs:
        if primary is None:
            primary = "docs"
            group(primary, "docs", "")
        groups[primary]["files"] += [c.path for c in changelogs]
    commits = []
    for key in sorted(groups, key=lambda k: (k != primary, order.index(k) if k in order else len(order))):
        data = groups[key]
        own_scope = scope if key == primary and scope else data["scope"]
        if key == primary and subject:
            text = subject
        elif data["type"] == "test":
            text = "add tests for " + ", ".join(sorted({_test_subject(f) for f in data["files"]}))[:60]
        else:
            names = sorted({Path(f).name for f in data["files"]})
            text = "update " + ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        commits.append({"message": conventional(data["type"], own_scope if len(groups) > 1 or own_scope else "", text),
                        "files": sorted(data["files"]), "area": key.split(":", 1)[-1]})
    return commits


# --------------------------------------------------------------------------- #
# git data (synchronous: the tools call these in a thread)
# --------------------------------------------------------------------------- #

def git(repo: Path, *args: str, timeout: float = 60) -> tuple[int, str]:
    try:
        from engine.sandbox.git_safety import git_argv

        # The repository's own config never runs programs (fsmonitor, hooks, filters, textconv...)
        done = subprocess.run(git_argv(repo, *args), capture_output=True, text=True, timeout=timeout, env=_git_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return done.returncode, (done.stdout or "") + (done.stderr if done.returncode else "")


def _git_env() -> dict:
    import os
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}


def repo_root(path: Path) -> Path | None:
    code, out = git(path, "rev-parse", "--show-toplevel")
    return Path(out.strip()).resolve() if code == 0 and out.strip() else None


def current_branch(repo: Path) -> str:
    code, out = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
    return out.strip() if code == 0 else ""


def default_branch(repo: Path, remote: str = "origin") -> str:
    code, out = git(repo, "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD")
    if code == 0 and out.strip().startswith(f"{remote}/"):
        return out.strip()[len(remote) + 1:]
    for name in ("main", "master", "trunk", "develop"):
        for ref in (f"refs/heads/{name}", f"refs/remotes/{remote}/{name}"):
            if git(repo, "show-ref", "--verify", "--quiet", ref)[0] == 0:
                return name
    return current_branch(repo) or "main"


def ref_exists(repo: Path, ref: str) -> bool:
    return git(repo, "rev-parse", "--verify", "--quiet", ref)[0] == 0


def changed_files(repo: Path) -> list[ChangedFile]:
    """Every uncommitted change (staged, unstaged, untracked; ignored files excluded) with line counts."""
    code, out = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if code != 0:
        return []
    entries = out.split("\0")
    files: dict[str, ChangedFile] = {}
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if status[0] in "RC":
            index += 1                                  # the original path follows
        letter = "?" if status == "??" else ("D" if "D" in status else ("A" if "A" in status else
                                                                       ("R" if "R" in status else "M")))
        files[path] = ChangedFile(path, letter)
    head = ref_exists(repo, "HEAD")
    if head:
        code, out = git(repo, "diff", "--numstat", "HEAD")
        for line in out.splitlines() if code == 0 else []:
            parts = line.split("\t")
            if len(parts) == 3 and parts[2] in files:
                files[parts[2]].added = int(parts[0]) if parts[0].isdigit() else 0
                files[parts[2]].removed = int(parts[1]) if parts[1].isdigit() else 0
    for item in files.values():
        if item.status == "?" or (item.status == "A" and not item.added):
            try:
                item.added = sum(1 for _ in (repo / item.path).open("rb"))
            except OSError:
                pass
    return sorted(files.values(), key=lambda f: f.path)


def is_ignored(repo: Path, relative: str) -> bool:
    return git(repo, "check-ignore", "-q", "--no-index", "--", relative)[0] == 0


def added_lines(repo: Path, relative: str, staged: bool) -> set[int] | None:
    """Line numbers (new side) a commit would add for the file; None = every line (new / untracked file)."""
    args = ["diff", "--no-color", "--no-ext-diff", "-U0"] + (["--cached"] if staged else ["HEAD"] if ref_exists(repo, "HEAD") else [])
    code, out = git(repo, *args, "--", relative)
    if code != 0 or not out.strip():
        tracked = git(repo, "ls-files", "--error-unmatch", "--", relative)[0] == 0
        return None if not tracked or not ref_exists(repo, "HEAD") else set()
    if re.search(r"^new file mode", out, re.M):
        return None
    lines: set[int] = set()
    for match in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", out, re.M):
        start, count = int(match.group(1)), int(match.group(2) if match.group(2) is not None else 1)
        lines.update(range(start, start + count))
    return lines


def secret_hits(repo: Path, files: list[str], staged: bool = False) -> list:
    """Secrets in the lines the commit would add (SecretHit list, values masked). Fixtures/examples are allowed."""
    from engine.coding.verification.security_gate import scan_secrets

    hits = []
    for relative in files:
        if staged:
            code, content = git(repo, "show", f":{relative}")
            if code != 0:
                continue                                        # deleted in the index
        else:
            path = repo / relative
            if not path.is_file():
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        added = added_lines(repo, relative, staged)
        for hit in scan_secrets(content, relative):
            if added is None or hit.line in added:
                hits.append(hit)
    return hits


def range_secret_hits(repo: Path, base: str) -> list:
    """Secrets ADDED by the commits base..HEAD (scanned before a push)."""
    from engine.coding.verification.security_gate import scan_secrets

    code, out = git(repo, "diff", "--no-color", "--no-ext-diff", "-U0", f"{base}..HEAD")
    if code != 0:
        return []
    hits, current, buffer = [], "", []

    def flush():
        if current and buffer:
            hits.extend(scan_secrets("\n".join(buffer), current))

    for line in out.splitlines():
        if line.startswith("+++ "):
            flush()
            current, buffer = (line[6:] if line.startswith("+++ b/") else ""), []
        elif line.startswith("+") and not line.startswith("+++"):
            buffer.append(line[1:])
    flush()
    return hits


# --------------------------------------------------------------------------- #
# Changelog (Keep a Changelog)
# --------------------------------------------------------------------------- #

def find_changelog(repo: Path) -> Path | None:
    for name in CHANGELOG_NAMES:
        if (repo / name).is_file():
            return repo / name
    return None


def add_changelog_entry(text: str, section: str, entry: str) -> tuple[str, bool]:
    """The changelog with `- entry` under ## [Unreleased] / ### section (created when missing). (text, changed)"""
    section = next((s for s in CHANGELOG_SECTIONS if s.lower() == (section or "").strip().lower()), "Changed")
    entry = " ".join((entry or "").split()).lstrip("-* ").strip()
    if not entry:
        return text, False
    lines = text.splitlines()
    release = re.compile(r"^##\s+(?!#)")
    unreleased = next((i for i, line in enumerate(lines) if re.match(r"^##\s+\[?unreleased\]?", line, re.IGNORECASE)), None)
    if unreleased is None:
        first = next((i for i, line in enumerate(lines) if release.match(line)), len(lines))
        block = ["## [Unreleased]", ""]
        if first == len(lines) and lines and lines[-1].strip():
            block = ["", *block]
        lines[first:first] = block
        unreleased = first + (1 if block[0] == "" else 0)
    end = next((i for i in range(unreleased + 1, len(lines)) if release.match(lines[i])), len(lines))
    block_text = "\n".join(lines[unreleased:end])
    if re.search(rf"^[-*]\s+{re.escape(entry)}\s*$", block_text, re.M):
        return text, False
    found: dict[str, int] = {}
    for i in range(unreleased + 1, end):
        match = re.match(r"^###\s+(\w+)", lines[i])
        if match:
            found.setdefault(match.group(1).capitalize(), i)
    if section in found:
        start = found[section]
        stop = next((i for i in range(start + 1, end) if lines[i].startswith("#")), end)
        insert = stop
        while insert - 1 > start and not lines[insert - 1].strip():
            insert -= 1
        lines[insert:insert] = [f"- {entry}"]
    else:
        rank = CHANGELOG_SECTIONS.index(section)
        later = [i for name, i in found.items() if name in CHANGELOG_SECTIONS and CHANGELOG_SECTIONS.index(name) > rank]
        position = min(later) if later else end
        while position - 1 > unreleased and not lines[position - 1].strip() and not later:
            position -= 1
        new_block = [f"### {section}", f"- {entry}", ""]
        if position > 0 and lines[position - 1].strip():
            new_block = ["", *new_block]
        lines[position:position] = new_block
    result = "\n".join(lines)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.rstrip("\n") + "\n", True


# --------------------------------------------------------------------------- #
# Evidence of the tests and the PR description
# --------------------------------------------------------------------------- #

def _count(value) -> int:
    return len(value) if isinstance(value, (list, tuple, set)) else int(value or 0)


def tests_evidence(context) -> dict[str, Any]:
    """
    Test runs recorded by CarlEgid for this chat: the verification of the current turn when it has runs, otherwise
    the tests of the latest delivery report of the chat. {"status": passed|failed|stale|not_run, "runs": [...],
    "source": ...}. Nothing is ever inferred from what the model says.
    """
    try:
        from engine.coding.verification.loop_hooks import session_for
        session = session_for(context)
    except Exception:
        session = None
    log = getattr(session, "evidence", None)
    if log is not None:
        records = [r for r in log.runs("test") if not r.cached]
        if records:
            runs = [{"command": r.command, "ok": r.ok, "passed": len(r.passed) or int((r.counts or {}).get("passed", 0)),
                     "failed": len(r.failing()) or int((r.counts or {}).get("failed", 0)), "failing": r.failing()[:6],
                     "after_last_change": r.edit_generation == log.generation} for r in records[-6:]]
            return {"status": _status(runs), "runs": runs, "source": "current turn"}
    try:
        services: ConversationStorage = context.services
        messages = services.conversations.list_messages(context.conversation_id)
    except Exception:
        messages = []
    for message in reversed(messages or []):
        for card in reversed(message.get("attachments") or []):
            if isinstance(card, dict) and card.get("kind") == "delivery_report":
                tests = card.get("tests") or {}
                runs = [{"command": run.get("source") or "tests", "ok": bool(run.get("ok")), "passed": _count(run.get("passed")),
                         "failed": _count(run.get("failed")), "failing": list(run.get("failing") or [])[:6],
                         "after_last_change": bool(run.get("after_last_change"))} for run in tests.get("runs") or []]
                if runs:
                    return {"status": tests.get("status") or _status(runs), "runs": runs,
                            "source": f"turn of {str(message.get('created_at') or '')[:16]}".strip()}
                return {"status": "not_run", "runs": [], "source": ""}
    return {"status": "not_run", "runs": [], "source": ""}


def _status(runs: list[dict]) -> str:
    if not runs:
        return "not_run"
    if not runs[-1]["after_last_change"]:
        return "stale"
    return "passed" if runs[-1]["ok"] else "failed"


def tests_markdown(tests: dict) -> list[str]:
    runs = tests.get("runs") or []
    if not runs:
        return ["- Not run: CarlEgid recorded no test run for these changes."]
    lines = []
    for run in runs[-4:]:
        mark = "✅" if run["ok"] else "❌"
        detail = f"{run['passed']} passed" + (f", {run['failed']} failed" if run["failed"] else "")
        failing = f": {', '.join(run['failing'][:3])}" if run.get("failing") else ""
        when = "" if run.get("after_last_change") else " (before the last change)"
        lines.append(f"- {mark} `{run['command'][:120]}` - {detail}{failing}{when}")
    if tests.get("status") == "stale":
        lines.append("- ⚠️ The code changed after the last recorded run: not re-verified.")
    return lines


def pr_body(summary: str, issue_line: str, changes: list[str], commits: list[str], tests: dict, risks: list[str],
            notes: str = "", evidence: list[str] | None = None) -> str:
    parts = ["## Summary", (summary or "").strip() or "(no summary)", ""]
    if issue_line:
        parts += [issue_line, ""]
    parts.append("## Changes")
    items = [c.strip() for c in changes if str(c).strip()] or [c for c in commits if c]
    parts += [f"- {item.lstrip('-* ').strip()}" for item in items[:20]] or ["- (see the commits)"]
    if changes and commits:
        parts += ["", "<details><summary>Commits</summary>", "", *[f"- {c}" for c in commits[:30]], "", "</details>"]
    parts += ["", "## Tests", *tests_markdown(tests)]
    if evidence:                                    # PC-8.15: the commit the tests cover (commit_evidence.py)
        parts += ["", *evidence]
    parts += ["", "## Risks"]
    parts += [f"- {r.lstrip('-* ').strip()}" for r in risks if str(r).strip()] or ["- None identified."]
    if notes.strip():
        parts += ["", notes.strip()]
    parts += ["", "---", "_Prepared with CarlEgid; test outcomes come from recorded runs, not from claims._"]
    return "\n".join(parts) + "\n"

