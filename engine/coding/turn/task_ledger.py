"""
Task ledger: the structured, durable state of a chat's task (agent.task_ledger, off by default).

The working memory holds what the model chose to write and the automatic "Code state"; nothing kept the parts of a
long task that must outlive compactions and restarts as checkable entries: the requirements and invariants, the
assumptions still to verify, the decisions with the alternatives discarded, the evidence collected, the dependencies
and the residual work. The ledger is that state, one entry per line with a stable id:

    ## Task ledger (kept by CarlEgid and by you)
    _version 7. Keep the [ids]; ... _
    ### Requirements and invariants
    - [R1] (pending) add a --json flag to the export command
    - [I1] (pending) keep the public API of export()
    ### Open assumptions (verify them)
    - [A1] (to verify) the export file is UTF-8
    ### Decisions (with the alternatives discarded)
    - [D1] (taken) cache by path; discarded: cache by content hash (slower on large files)
    ### Evidence
    - [E1] (passed) run_tests tests/test_export.py
    ### Debugging
    - [H1] (open) the cache is not invalidated; predicts: a second read returns the old value
    - [X1] (done) run_python scripts/probe.py -> "stale"; tells apart H1, H2
    ### Dependencies and residual work
    - [W1] (pending) update the CLI documentation
    ### Work by system boundary
    - api: engine/api/routes/export.py
    - callers (repository index): engine/cli/main.py

Where it lives: as this section of the chat's working memory (engine/memory/working_memory.py), so the model reads it
at the start of every turn and edits it with the existing update_working_memory tool (section "Task ledger"); during a
turn the loop's copy is saved with every step of the durable task state (part "ledger" of
engine/agents/runs/task_store), so a crash resume finds it whole. The version counts every change.

The preservation rule (Anthropic's long-running harness keeps its feature list in a structured file the agent may
only flip the status of, "unacceptable to remove or edit tests"; compaction alone did not keep the requirements):
an entry of a MUST-KEEP kind (requirement, invariant, open assumption) is never removed - not by a model rewrite that
leaves it out, not by a compaction, not by the size cap. The model closes it by changing its status ("met",
"dropped: <why>", "verified", "refuted"), and it stays visible. The other kinds are capped (the oldest go first).

Pure: no I/O. engine/agents/loop/task_ledger_hooks.py feeds it from the turn and saves it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTION_NAME = "Task ledger"
SECTION_TITLE = f"## {SECTION_NAME} (kept by CarlEgid and by you)"
SECTION_PATTERN = re.compile(rf"\n*^## {re.escape(SECTION_NAME)}\b[^\n]*\n.*?(?=^## |\Z)", re.DOTALL | re.MULTILINE)
HOW_TO_EDIT = ("Keep the [ids]: change an entry's (status) or text, add entries without an id under their heading; "
               "an entry you leave out is kept. Close a requirement with (met) or (dropped: why), an assumption with "
               "(verified) or (refuted).")

REQUIREMENT, INVARIANT, ASSUMPTION, DECISION, EVIDENCE, HYPOTHESIS, EXPERIMENT, WORK = "RIADEHXW"
MUST_KEEP = (REQUIREMENT, INVARIANT, ASSUMPTION)
# (heading, kinds listed under it, kind of an entry written there without an id)
HEADINGS = (
    ("Requirements and invariants", (REQUIREMENT, INVARIANT), REQUIREMENT),
    ("Open assumptions (verify them)", (ASSUMPTION,), ASSUMPTION),
    ("Decisions (with the alternatives discarded)", (DECISION,), DECISION),
    ("Evidence", (EVIDENCE,), EVIDENCE),
    ("Debugging", (HYPOTHESIS, EXPERIMENT), HYPOTHESIS),
    ("Dependencies and residual work", (WORK,), WORK),
)
BOUNDARY_HEADING = "Work by system boundary"
# A heading the model wrote in its own words: the kind of the entries without an id under it
HEADING_WORDS = (
    (re.compile(r"assum|ipotes[ie] di lavoro"), ASSUMPTION), (re.compile(r"decision|decisi|discard"), DECISION),
    (re.compile(r"evidence|prove|checks?\b|tests? run"), EVIDENCE), (re.compile(r"debug|hypothes|ipotes"), HYPOTHESIS),
    (re.compile(r"residual|remaining|depend|work|todo|pending"), WORK), (re.compile(r"requirement|invariant|requisit"),
                                                                        REQUIREMENT),
)
DEFAULT_STATUS = {REQUIREMENT: "pending", INVARIANT: "pending", ASSUMPTION: "to verify", DECISION: "taken",
                  EVIDENCE: "recorded", HYPOTHESIS: "open", EXPERIMENT: "done", WORK: "pending"}
# The kinds that are not must-keep: at most this many each (the oldest closed ones go first, then the oldest)
CAPS = {DECISION: 12, EVIDENCE: 12, HYPOTHESIS: 6, EXPERIMENT: 8, WORK: 15}
MAX_MUST_KEEP = 40                 # must-keep entries ADDED beyond this are refused (the existing ones always stay)
MAX_TEXT_CHARS = 240
CLOSED = re.compile(r"^(met|done|dropped|verified|refuted|passed|confirmed|completed|cancelled|superseded)\b", re.I)

ENTRY_LINE = re.compile(r"^\s*[-*]\s+(?:\[([A-Z])(\d+)\]\s*)?(?:\(([^)]{1,80})\)\s*)?(.+?)\s*$")
SUBHEADING = re.compile(r"^###\s+(.+?)\s*$")


@dataclass
class Entry:
    kind: str
    number: int
    text: str
    status: str = ""
    key: str = ""                      # the loop's own identity of the entry ("req:3", "todo:a", "test:<label>")

    @property
    def id(self) -> str:
        return f"{self.kind}{self.number}"

    @property
    def closed(self) -> bool:
        return bool(CLOSED.match(self.status or ""))

    def line(self) -> str:
        return f"- [{self.id}] ({self.status or DEFAULT_STATUS[self.kind]}) {self.text}"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "number": self.number, "text": self.text, "status": self.status, "key": self.key}


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())[:MAX_TEXT_CHARS]


@dataclass
class TaskLedger:
    entries: list[Entry] = field(default_factory=list)
    boundaries: dict[str, list[str]] = field(default_factory=dict)
    version: int = 0
    refused: int = 0                   # must-keep entries refused by MAX_MUST_KEEP (reported, never silent)

    # ------------------------------------------------------------------ lookup and change
    def get(self, entry_id: str) -> Entry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    def by_key(self, key: str) -> Entry | None:
        return next((e for e in self.entries if key and e.key == key), None) if key else None

    def of(self, *kinds: str) -> list[Entry]:
        return [e for e in self.entries if e.kind in kinds]

    def must_keep(self) -> list[Entry]:
        return self.of(*MUST_KEEP)

    def _next_number(self, kind: str) -> int:
        return max((e.number for e in self.entries if e.kind == kind), default=0) + 1

    def add(self, kind: str, text: str, status: str = "", key: str = "") -> Entry | None:
        """Adds an entry, or updates the one with the same key (or the same text and kind). None when refused."""
        text = _clean(text)
        if not text or kind not in DEFAULT_STATUS:
            return None
        status = _clean(status)[:80]
        same = self.by_key(key) or next((e for e in self.entries if e.kind == kind and e.text.lower() == text.lower()),
                                        None)
        if same is not None:
            changed = (same.text, same.status) != (text, status or same.status)
            same.text, same.status, same.key = text, status or same.status, same.key or key
            if changed:
                self.version += 1
            return same
        if kind in MUST_KEEP and len(self.must_keep()) >= MAX_MUST_KEEP:
            self.refused += 1
            return None
        entry = Entry(kind, self._next_number(kind), text, status or DEFAULT_STATUS[kind], key)
        self.entries.append(entry)
        self._cap(kind)
        self.version += 1
        return entry

    def set_status(self, key: str, status: str) -> None:
        entry = self.by_key(key)
        if entry is not None and status and entry.status != status:
            entry.status = _clean(status)[:80]
            self.version += 1

    def set_boundaries(self, groups: dict[str, list[str]]) -> None:
        groups = {name: list(paths) for name, paths in groups.items() if paths}
        if groups != self.boundaries:
            self.boundaries = groups
            self.version += 1

    def _cap(self, kind: str) -> None:
        limit = CAPS.get(kind)
        same = self.of(kind)
        while limit is not None and len(same) > limit:
            victim = next((e for e in same if e.closed), same[0])
            self.entries.remove(victim)
            same.remove(victim)

    # ------------------------------------------------------------------ the model's edits
    def merge_text(self, text: str) -> list[str]:
        """
        Applies a ledger the model wrote (the section, with or without its title). Entries with a known id take the
        written text and status; entries without an id are added under their heading's kind; entries left out stay.
        Returns the ids of the must-keep entries the text left out (kept anyway).
        """
        written = parse_entries(text)
        seen: set[str] = set()
        for kind, number, status, body in written:
            if number is not None:
                entry = self.get(f"{kind}{number}")
                if entry is not None:
                    seen.add(entry.id)
                    new_text, new_status = _clean(body) or entry.text, _clean(status)[:80] or entry.status
                    if (new_text, new_status) != (entry.text, entry.status):
                        entry.text, entry.status = new_text, new_status
                        self.version += 1
                    continue
            added = self.add(kind, body, status)
            if added is not None:
                seen.add(added.id)
        return [e.id for e in self.must_keep() if e.id not in seen] if written else []

    # ------------------------------------------------------------------ rendering
    def render(self, max_chars: int = 0) -> str:
        """
        The section. max_chars (0 = no cap) trims the capped kinds, oldest first, never a must-keep entry: the
        text may exceed max_chars when the must-keep entries alone do.
        """
        dropped: set[int] = set()
        while True:
            text = self._render(dropped)
            if not max_chars or len(text) <= max_chars:
                return text
            victim = next((id(e) for e in self.entries if e.kind not in MUST_KEEP and id(e) not in dropped), None)
            if victim is None:
                return text
            dropped.add(victim)

    def _render(self, dropped: set[int]) -> str:
        lines = [SECTION_TITLE, f"_version {self.version}. {HOW_TO_EDIT}_"]
        for heading, kinds, _ in HEADINGS:
            items = [e for e in self.entries if e.kind in kinds and id(e) not in dropped]
            if items:
                lines.append(f"### {heading}")
                lines += [e.line() for e in sorted(items, key=lambda e: (kinds.index(e.kind), e.number))]
        if self.boundaries:
            lines.append(f"### {BOUNDARY_HEADING}")
            lines += [f"- {name}: {', '.join(paths)}" for name, paths in self.boundaries.items()]
        if self.refused:
            lines.append(f"({self.refused} requirement(s) not added: the ledger holds {MAX_MUST_KEEP} at most)")
        return "\n".join(lines)

    def must_keep_text(self) -> str:
        """The must-keep entries alone (what a compaction summary carries verbatim); "" when there are none."""
        items = self.must_keep()
        if not items:
            return ""
        return "\n".join([f"Task ledger, version {self.version} (requirements, invariants and open assumptions: "
                          "keep every one):", *(e.line() for e in items)])

    def is_empty(self) -> bool:
        return not self.entries and not self.boundaries

    # ------------------------------------------------------------------ durable state
    def to_state(self) -> dict:
        return {"version": self.version, "entries": [e.to_dict() for e in self.entries],
                "boundaries": {k: list(v) for k, v in self.boundaries.items()}, "refused": self.refused}

    @classmethod
    def from_state(cls, state: dict | None) -> "TaskLedger":
        state = state or {}
        entries = [Entry(str(e.get("kind")), int(e.get("number") or 0), _clean(e.get("text")), str(e.get("status") or ""),
                         str(e.get("key") or "")) for e in state.get("entries") or []
                   if isinstance(e, dict) and e.get("kind") in DEFAULT_STATUS and e.get("text")]
        return cls(entries, {str(k): [str(p) for p in v] for k, v in (state.get("boundaries") or {}).items()},
                   int(state.get("version") or 0), int(state.get("refused") or 0))

    def absorb(self, other: "TaskLedger") -> None:
        """Takes the entries of a saved ledger this one lacks (a resume: nothing saved is lost)."""
        for entry in other.entries:
            mine = self.by_key(entry.key) if entry.key else self.get(entry.id)
            if mine is None or (not entry.key and mine.text.lower() != entry.text.lower()):
                if mine is not None:                       # the same id holds another entry: a new number
                    entry = Entry(entry.kind, self._next_number(entry.kind), entry.text, entry.status, entry.key)
                self.entries.append(entry)
            elif entry.status and mine.status != entry.status and not mine.closed:
                mine.status = entry.status
        if other.boundaries and not self.boundaries:
            self.boundaries = dict(other.boundaries)
        self.version = max(self.version, other.version) + 1

    @classmethod
    def parse(cls, text: str) -> "TaskLedger":
        """A ledger from its rendered section (the copy kept in the working memory)."""
        ledger = cls()
        match = re.search(r"^_version (\d+)\b", text or "", re.MULTILINE)
        for kind, number, status, body in parse_entries(text):
            if number is not None and ledger.get(f"{kind}{number}") is None:
                ledger.entries.append(Entry(kind, number, _clean(body), _clean(status)[:80] or DEFAULT_STATUS[kind]))
            else:
                ledger.add(kind, body, status)
        heading = None
        for line in (text or "").splitlines():
            sub = SUBHEADING.match(line)
            if sub:
                heading = sub.group(1)
            elif heading == BOUNDARY_HEADING and line.startswith("- ") and ": " in line:
                name, _, paths = line[2:].partition(": ")
                ledger.boundaries[name.strip()] = [p.strip() for p in paths.split(",") if p.strip()]
        ledger.version = int(match.group(1)) if match else ledger.version
        return ledger


def parse_entries(text: str) -> list[tuple[str, int | None, str, str]]:
    """(kind, number or None, status, text) of every entry line of a ledger text, kind from the id or the heading."""
    found: list[tuple[str, int | None, str, str]] = []
    default = REQUIREMENT
    in_entries = True
    for line in (text or "").splitlines():
        sub = SUBHEADING.match(line)
        if sub:
            title = sub.group(1).lower()
            in_entries = not title.startswith(BOUNDARY_HEADING.lower())
            default = next((kind for words, kind in HEADING_WORDS if words.search(title)), default)
            continue
        if not in_entries or line.startswith(("## ", "_version")):
            continue
        match = ENTRY_LINE.match(line)
        if not match:
            continue
        letter, number, status, body = match.groups()
        kind = letter if letter in DEFAULT_STATUS else default
        found.append((kind, int(number) if letter in DEFAULT_STATUS and number else None, status or "", body))
    return found


def split_ledger(memory: str) -> tuple[str, str]:
    """(the working memory without the ledger, the ledger section) - ("memory", "") when there is none."""
    match = SECTION_PATTERN.search(memory or "")
    if not match:
        return (memory or "").strip(), ""
    return ((memory[:match.start()] + "\n\n" + memory[match.end():]).strip(), match.group(0).strip())


def with_ledger(memory: str, section: str) -> str:
    """The working memory with its ledger section replaced by `section` (placed before the automatic code state)."""
    from engine.coding.turn.work_state import split_code_state

    rest, _ = split_ledger(memory)
    written, state = split_code_state(rest)
    return "\n\n".join(part for part in (written, section.strip(), state) if part)


def keep_ledger(content: str, section: str, current: str) -> str | None:
    """
    update_working_memory on a notepad that holds a ledger: the whole new notepad (None = not a ledger write and not a
    rewrite: a plain section update, left to the tool). A write of the ledger merges by id (left-out entries stay); a
    rewrite of the whole notepad keeps the ledger, merging the one it carries.
    """
    _, stored = split_ledger(current or "")
    if not stored:
        return None
    name = section.lstrip("#").strip().lower()
    if name and not name.startswith(SECTION_NAME.lower()):
        return None
    ledger = TaskLedger.parse(stored)
    if name:                                           # the ledger section alone
        ledger.merge_text(content)
        return with_ledger(current, ledger.render())
    rest, written = split_ledger(content)
    if written:
        ledger.merge_text(written)
    return with_ledger(rest, ledger.render())
