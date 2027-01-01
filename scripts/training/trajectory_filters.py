"""
What the trajectory export (export_trajectories.py) leaves out beyond its success filter, and whose names it masks
(decision D110), read from the same read-only conversation database:

  sensitive_chats(conn)   chats marked sensitive: the confidential-data marks (sensitive_chats table: health, legal,
                          financial; engine/security/privacy/sensitive.py) and the chats that called a tool of a
                          sensitive domain agent (health, psychology, finance, legal, security)
  security_findings(state) the turn's verification reported a security finding (secret, vulnerable dependency,
                          insecure code), blocking or not
  BenchIndex              the coding-bench tasks (bench/tasks, bench/suite_v2, bench/suite_micro): a turn naming a
                          task id, or whose request is a task's prompt (sha256 of the normalised text) or contains it
  known_people(conn)      the names of the owner and of other people: user accounts, contacts, and the names stated
                          in the long-term memories about the user ("my name is ...", "si chiama ...")
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
DOMAINS_DIR = PROJECT_DIR / "engine" / "domains"
BENCH_DIR = PROJECT_DIR / "bench"
# The domain agents whose chats are sensitive (D110): category -> agent folder under engine/domains
SENSITIVE_AGENTS = {"health": "everyday/health", "psychology": "humanities/psychology",
                    "financial": "professional/finance", "legal": "professional/legal",
                    "security": "computing/security"}
# Verification finding kinds of the security gate (engine/coding/verification/findings.py)
SECURITY_FINDINGS = frozenset({"secret_leak", "vulnerable_dependency", "insecure_code"})
# the coding-bench sets no training example may be; "unseen" and "unseen_tw8" are the frozen held-out sets
# (CODE-UNSEEN): a run on them must never become a training example either
BENCH_SUITES = {"v1": "tasks", "v2": "suite_v2", "micro": "suite_micro", "unseen": "heldout/code_unseen16",
                "unseen_tw8": "heldout/code_unseen_tw8"}
MIN_PROMPT_CONTAINED = 40                 # a bench prompt this long found inside a request marks it as the task
_STATED_NAME = re.compile(r"(?i:\b(?:name is|mi chiamo|si chiama|nome è)\s+)"
                          r"([A-ZÀ-Ý][\w'’-]+(?:\s+[A-ZÀ-Ý][\w'’-]+){0,2})")


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def normalised(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def text_sha256(text: str) -> str:
    return hashlib.sha256(normalised(text).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# Sensitive chats and security findings
# --------------------------------------------------------------------------- #

def sensitive_tool_names(domains_dir: Path = DOMAINS_DIR) -> dict[str, str]:
    """{tool name: category} of the sensitive agents' tools (class attribute `name = "..."`, read without import)."""
    names: dict[str, str] = {}
    for category, folder in SENSITIVE_AGENTS.items():
        for path in sorted((domains_dir / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if (isinstance(item, ast.Assign) and len(item.targets) == 1
                                and isinstance(item.targets[0], ast.Name) and item.targets[0].id == "name"
                                and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str)):
                            names[item.value.value] = category
    return names


def sensitive_chats(conn: sqlite3.Connection, tool_names: dict[str, str] | None = None) -> dict[str, list[str]]:
    """{chat id: categories} of every chat marked sensitive or that used a sensitive agent's tool."""
    tool_names = sensitive_tool_names() if tool_names is None else tool_names
    chats: dict[str, set[str]] = {}
    if "sensitive_chats" in _tables(conn):
        for row in conn.execute("SELECT conversation_id, categories FROM sensitive_chats"):
            try:
                categories = json.loads(row[1] or "[]")
            except ValueError:
                categories = ["unknown"]
            chats.setdefault(row[0], set()).update(categories if isinstance(categories, list) else ["unknown"])
    if tool_names:
        marks = ",".join("?" * len(tool_names))
        for row in conn.execute(f"SELECT DISTINCT conversation_id, tool_name FROM messages WHERE role = 'tool' "
                                f"AND tool_name IN ({marks})", tuple(tool_names)):
            chats.setdefault(row[0], set()).add(tool_names[row[1]])
    return {chat: sorted(categories) for chat, categories in chats.items()}


def security_findings(state: dict) -> bool:
    findings = (state.get("verification") or {}).get("findings") or []
    return any(isinstance(f, dict) and f.get("kind") in SECURITY_FINDINGS for f in findings)


# --------------------------------------------------------------------------- #
# Benchmark tasks
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class BenchTask:
    key: str                     # "01_off_by_one" (v1), "v2/01_invoice_rounding", "micro/m01_clamp_order"
    id: str                      # the task folder name
    prompt: str                  # normalised
    prompt_sha256: str
    spec_sha256: str             # sha256 of task.yaml (the frozen set's reference)


class BenchIndex:
    """The coding-bench tasks a training example must never be (the evaluation would leak into training)."""

    def __init__(self, tasks: list[BenchTask]):
        self.tasks = tasks
        self._by_hash = {task.prompt_sha256: task.key for task in tasks}
        ids = sorted({task.id for task in tasks}, key=len, reverse=True)
        self._ids = re.compile(r"(?<![\w])(" + "|".join(map(re.escape, ids)) + r")(?![\w])") if ids else None

    @classmethod
    def load(cls, root: Path = BENCH_DIR) -> "BenchIndex":
        tasks = []
        for suite, folder in BENCH_SUITES.items():
            for spec_file in sorted(Path(root, folder).glob("*/task.yaml")):
                raw = spec_file.read_bytes()
                spec = yaml.safe_load(raw.decode("utf-8")) or {}
                prompt = str(spec.get("prompt") or "")
                task_id = spec_file.parent.name
                tasks.append(BenchTask(task_id if suite == "v1" else f"{suite}/{task_id}", task_id,
                                       normalised(prompt), text_sha256(prompt), hashlib.sha256(raw).hexdigest()))
        return cls(tasks)

    def match(self, messages: list[dict]) -> str | None:
        """The key of the bench task the turn is (None: none): by prompt hash, by contained prompt, by task id."""
        request = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
        key = self._by_hash.get(text_sha256(request))
        if key:
            return key
        plain = normalised(request)
        for task in self.tasks:
            if len(task.prompt) >= MIN_PROMPT_CONTAINED and task.prompt in plain:
                return task.key
        if self._ids is not None:
            found = self._ids.search(json.dumps(messages, ensure_ascii=False))
            if found:
                return next(task.key for task in self.tasks if task.id == found.group(1))
        return None

    def reference(self, suites: tuple[str, ...] = ("v1", "v2")) -> list[dict]:
        """The subset of the coding bench the frozen evaluation set points to (task keys + task.yaml hashes)."""
        prefixes = tuple(f"{suite}/" for suite in suites if suite != "v1")
        return [{"key": task.key, "task_yaml_sha256": task.spec_sha256} for task in self.tasks
                if task.key.startswith(prefixes) or ("v1" in suites and "/" not in task.key)]


# --------------------------------------------------------------------------- #
# People's names
# --------------------------------------------------------------------------- #

def known_people(conn: sqlite3.Connection) -> list[str]:
    """Names of the owner and of other people: accounts, contacts, names stated in the memories."""
    tables, names = _tables(conn), []
    if "users" in tables:
        names += [row[0] for row in conn.execute("SELECT display_name FROM users")]
    if "contacts" in tables:
        names += [row[0] for row in conn.execute("SELECT name FROM contacts")]
    if "memories" in tables:
        for row in conn.execute("SELECT description, content FROM memories WHERE type = 'user'"):
            for text in row:
                names += [found.group(1) for found in _STATED_NAME.finditer(text or "")]
    return [name for name in names if name]
