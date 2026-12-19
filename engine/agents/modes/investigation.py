"""
Investigation notebook: the method for a hard problem with no known answer (agent.investigation; the owner, 2026-10-31:
"make this device work on Linux when only a vendor Windows app supports it"). A smaller model guesses; here the code
keeps the method so the model does not have to remember it.

    goal + executable success check -> who already does this, where is that knowledge stored -> sources by kind, ranked
    by expected information over cost -> facts with where they came from -> a hypothesis with a prediction -> outcome
    -> a failure says what is missing and names the next source -> tried branches stay closed

Why not the task ledger (engine/coding/turn/task_ledger.py), the nearest record: it lives inside the working memory,
which goes stale after three of the person's messages and is capped at 6000 characters, and it exists in coding turns
only. An investigation spans many turns of any kind. The ledger's rules are kept: stable ids, nothing is ever removed
(an entry is closed by its status), must-keep content survives. engine/agents/modes/debug_experiments.py gave the
hypothesis / prediction / outcome shape.

Pure: no I/O. engine/memory/investigations.py stores it, engine/tools/personal/investigation.py is the model's door,
engine/agents/modes/investigation_turn.py joins it to the turn.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from engine.core.i18n import mark

OPEN, PROVEN, DISPROVEN, CLOSED = "open", "proven", "disproven", "closed"
TRIED = "tried"
MAX_TEXT_CHARS = 300
MAX_ENTRIES = 80                   # facts and hypotheses each; beyond it an addition is refused, nothing is dropped
MAX_EARLIER = 3                    # reports of the chat's closed investigations kept with the new one
FACTS_FOR_HYPOTHESIS = 2           # new facts since the last hypothesis before one is asked for
SAME_BRANCH = 0.8                  # word overlap with a disproven hypothesis that makes it the same closed branch
PROPOSALS_BEFORE_SKIP = 2          # a proposal ignored this many times: its branch is closed, the next one comes
REPORT_LIST_ITEMS = 12


@dataclass(frozen=True)
class SourceKind:
    key: str
    label: str
    cost: int                      # 1 cheap .. 3 needs the owner or long work
    information: int               # 1 little .. 3 usually decides the question
    how: str
    words: str = ""                # what a failed hypothesis says is missing, when this source would supply it


# Inspection for compatibility only: a supplied binary is read as text, inside the sandbox, and never run or patched
BINARY_RULE = ("Look at binaries the owner supplied only in the sandbox: inspect_file for the type and the archive "
               "listing, run_shell with `file` and `strings` for the readable text. Never run them. No reverse "
               "engineering tools. Anything to download: ask the owner first, with its size.")
CATALOGUE = (
    SourceKind("people", "who already does this", 1, 3,
               "Search who already solved this and where that knowledge is stored: forums, issue trackers, wikis "
               "(web_search, deep_research).", r"who|chi |people|community|forum|issue"),
    SourceKind("similar_projects", "similar open projects", 1, 3,
               "Find open projects for the same device, family or chip and read how they do it (web_search, "
               "fetch_webpage).", r"similar|project|progett|chip|family|famiglia|model"),
    SourceKind("logs", "logs of this computer", 1, 2,
               "Read what this computer already reports: system logs and device listings (run_shell, read-only "
               "commands: dmesg, lsusb, journalctl).", r"\blogs?\b|error|errore|dmesg|detect|rilev"),
    SourceKind("docs", "documentation", 1, 2,
               "Read datasheets, manuals and specifications (web_search, fetch_webpage, search_documents).",
               r"\bdocs?\b|document|manual|datasheet|spec"),
    SourceKind("source_code", "source code", 2, 3,
               "Read the code that handles this today (search_code, read_file, web_search for the repository).",
               r"source|sorgent|\bcode\b|codice|function|funzion|format"),
    SourceKind("drivers", "drivers", 2, 2,
               "Read existing drivers for this class of device and what the operating system already binds (run_shell "
               "read-only: lsmod, modinfo; web_search for the kernel driver).",
               r"driver|kernel|modul|bind|class|classe"),
    SourceKind("vendor_app", "vendor application", 3, 2, f"Inspect the vendor application. {BINARY_RULE}",
               r"vendor|produttore|windows|\bapp\b|application|applicazion|firmware|binar"),
    SourceKind("protocol_traces", "protocol traces", 3, 3,
               "Ask the owner for a capture of the working exchange (you cannot make one yourself): ask_user, saying "
               "exactly what to capture.", r"protocol|protocoll|packet|pacchett|command|comand|trace|traccia|capture|"
                                           r"cattur|message|messagg|handshake|register|registr"),
)
KINDS = {kind.key: kind for kind in CATALOGUE}
RANKED = sorted(CATALOGUE, key=lambda kind: -kind.information / kind.cost)

REPORT_TITLE = mark("Investigation report: {goal}")
REPORT_CHECK = mark("Success check: {check}")
REPORT_NO_CHECK = mark("no success check yet")
REPORT_PROVEN = mark("Proven")
REPORT_DISPROVEN = mark("Disproven")
REPORT_OPEN = mark("Open")
REPORT_FACTS = mark("Facts and where they came from")
REPORT_NONE = mark("nothing yet")
REPORT_CLOSED_BRANCH = mark("closed branch")
REPORT_NEXT = mark("next")


def clean(text: object) -> str:
    return " ".join(str(text or "").split())[:MAX_TEXT_CHARS]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


def same_branch(first: str, second: str) -> bool:
    one, two = _words(first), _words(second)
    return bool(one and two) and len(one & two) / len(one | two) >= SAME_BRANCH


class Refused(ValueError):
    """An addition the notebook does not take; the message says what to do instead."""


@dataclass
class Notebook:
    goal: str = ""
    check: str = ""
    status: str = OPEN                                      # open | proven | disproven | closed
    outcome: str = ""                                       # what closed it
    facts: list[dict] = field(default_factory=list)         # id, text, kind, where
    hypotheses: list[dict] = field(default_factory=list)    # id, text, prediction, status, result, missing
    sources: dict[str, dict] = field(default_factory=dict)  # kind -> state (tried | closed), reason, facts
    proposals: dict[str, int] = field(default_factory=dict) # proposal key -> times made with nothing following
    facts_at_hypothesis: int = 0
    next_key: str = ""
    next_step: str = ""
    earlier: list[str] = field(default_factory=list)        # reports of the chat's earlier investigations
    causal = False      # RSN-6 (reasoning.causal_hypotheses, engine/agents/reasoning/causal.py): set per turn, not stored

    # ------------------------------------------------------------------ storage form
    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> "Notebook":
        data = json.loads(text)
        return cls(**{name: data[name] for name in cls.__dataclass_fields__ if name in data})

    @property
    def active(self) -> bool:
        return self.status == OPEN

    def progress(self) -> tuple[int, int, int]:
        """What counts as moving on: a new fact, an outcome, a source closed by the model."""
        settled = sum(1 for entry in self.hypotheses if entry["status"] != OPEN)
        return len(self.facts), settled, len(self.sources)

    # ------------------------------------------------------------------ operations
    def start(self, goal: str = "", check: str = "") -> None:
        self.goal, self.check = clean(goal) or self.goal, clean(check) or self.check
        self.propose()

    def add_fact(self, text: str, kind: str, where: str) -> dict:
        text, where = clean(text), clean(where)
        if not text or not where:
            raise Refused("A fact needs its text and where it came from (a URL, path, command or document).")
        if kind not in KINDS:
            raise Refused(f"Unknown source kind. Kinds: {', '.join(KINDS)}.")
        duplicate = next((entry for entry in self.facts if entry["text"].lower() == text.lower()), None)
        if duplicate:
            return duplicate
        if len(self.facts) >= MAX_ENTRIES:
            raise Refused(f"The notebook holds {MAX_ENTRIES} facts: resolve what you have instead.")
        entry = {"id": f"F{len(self.facts) + 1}", "text": text, "kind": kind, "where": where}
        self.facts.append(entry)
        source = self.sources.setdefault(kind, {"state": TRIED, "reason": "", "facts": 0})
        source["facts"] += 1
        self.proposals.clear()                              # a new fact: every ignored proposal counts again
        self.propose()
        return entry

    def add_hypothesis(self, text: str, prediction: str) -> dict:
        text, prediction = clean(text), clean(prediction)
        if not text or not prediction:
            raise Refused("A hypothesis needs its text and a prediction a test can contradict.")
        for entry in self.hypotheses:
            if entry["status"] == DISPROVEN and same_branch(entry["text"], text):
                raise Refused(f"Closed branch: {entry['id']} was disproven ({entry['result']}). Follow another one.")
            if entry["status"] == OPEN and same_branch(entry["text"], text):
                raise Refused(f"Already open as {entry['id']}: test it.")
        if len(self.hypotheses) >= MAX_ENTRIES:
            raise Refused(f"The notebook holds {MAX_ENTRIES} hypotheses: report what you have.")
        entry = {"id": f"H{len(self.hypotheses) + 1}", "text": text, "prediction": prediction, "status": OPEN,
                 "result": "", "missing": ""}
        if self.causal:
            from engine.agents.reasoning import causal
            causal.annotate(entry)                          # cause / effect / mechanism, when the text has that form
        self.hypotheses.append(entry)
        self.facts_at_hypothesis = len(self.facts)
        self.propose()
        return entry

    def resolve(self, entry_id: str, outcome: str, result: str, missing: str = "") -> None:
        """A hypothesis (H3), a source kind ("logs": closed) or the goal ("goal": proven / disproven)."""
        result, missing, entry_id = clean(result), clean(missing), str(entry_id or "").strip()
        if not result:
            raise Refused("Say what was observed.")
        if entry_id.lower() == "goal":
            if outcome not in (PROVEN, DISPROVEN):
                raise Refused("The goal resolves as proven (its success check passed) or disproven.")
            self.status, self.outcome = outcome, result
            self.next_key, self.next_step = "", ""
            return
        if entry_id in KINDS:
            if outcome != CLOSED:
                raise Refused("A source resolves as closed.")
            source = self.sources.setdefault(entry_id, {"state": TRIED, "reason": "", "facts": 0})
            source.update(state=CLOSED, reason=result)
            self.propose()
            return
        entry = next((item for item in self.hypotheses if item["id"].lower() == entry_id.lower()), None)
        if entry is None:
            raise Refused(f"No entry {entry_id!r}. Give a hypothesis id, a source kind or 'goal'.")
        if entry["status"] != OPEN:
            raise Refused(f"{entry['id']} is already {entry['status']}: tried branches stay closed.")
        if outcome not in (PROVEN, DISPROVEN):
            raise Refused("A hypothesis resolves as proven or disproven.")
        if outcome == DISPROVEN and not missing:
            raise Refused("A failure must say what is missing: pass it in 'missing'.")
        entry.update(status=outcome, result=result, missing=missing)
        self.propose()

    def close(self, reason: str) -> None:
        self.status, self.outcome = CLOSED, clean(reason)
        self.next_key, self.next_step = "", ""

    # ------------------------------------------------------------------ the deterministic next step
    def _kind_for(self, missing: str) -> SourceKind | None:
        """The first source still untouched that a failure's "missing" text names."""
        lowered = missing.lower()
        return next((kind for kind in RANKED if kind.key not in self.sources and kind.words
                     and re.search(kind.words, lowered)), None)

    def _usable(self, key: str) -> bool:
        return self.proposals.get(key, 0) < PROPOSALS_BEFORE_SKIP

    def propose(self) -> str:
        """The next step, from the notebook alone. The same notebook always gives the same step."""
        self.next_key, self.next_step = self._next()
        return self.next_step

    def _next(self) -> tuple[str, str]:
        if not self.goal:
            return "goal", "Ask the owner what the goal is, then call investigation start."
        if not self.check:
            return "check", ("Fix an executable success check: a command or observation that says the goal is reached. "
                             "Then call investigation start with check.")
        if self.causal:                                     # RSN-6: one question that removes the most first
            from engine.agents.reasoning import causal
            step = causal.next_step(self.hypotheses)
            if step and self._usable(step[0]):
                return step
        pending = next((entry for entry in self.hypotheses
                        if entry["status"] == OPEN and self._usable(entry["id"])), None)
        if pending:
            return pending["id"], (f"Test {pending['id']} ({pending['text']}): predicted {pending['prediction']}. "
                                   f"Then resolve it.")
        fresh = len(self.facts) - self.facts_at_hypothesis
        if fresh >= FACTS_FOR_HYPOTHESIS and self._usable(f"form{len(self.facts)}"):
            return f"form{len(self.facts)}", (f"{fresh} new facts: turn them into one hypothesis with a prediction "
                                              f"(add_hypothesis).")
        failed = next((entry for entry in reversed(self.hypotheses) if entry["status"] == DISPROVEN), None)
        chosen = self._kind_for(failed["missing"]) if failed else None
        chosen = chosen or next((kind for kind in RANKED if kind.key not in self.sources), None)
        if chosen is None:
            return "end", "Every source kind is tried or closed: report proven, disproven and open, and ask the owner."
        because = f" Missing: {failed['missing']}." if failed and failed["missing"] else ""
        return chosen.key, f"Next source: {chosen.label}.{because} {chosen.how} Record each fact with add_fact."

    def stalled(self) -> str:
        """Steps went by with nothing new: the proposal counts as ignored; ignored twice, its branch closes."""
        key = self.next_key or self._next()[0]
        self.proposals[key] = self.proposals.get(key, 0) + 1
        if key in KINDS and self.proposals[key] >= PROPOSALS_BEFORE_SKIP:
            self.sources.setdefault(key, {"state": TRIED, "reason": "", "facts": 0}).update(
                state=CLOSED, reason="proposed twice, no fact came of it")
        return self.propose()

    # ------------------------------------------------------------------ what people and the model read
    def closed_branches(self) -> list[str]:
        branches = [f"{entry['id']} {entry['text']}" for entry in self.hypotheses if entry["status"] == DISPROVEN]
        return branches + [f"{KINDS[key].label if key in KINDS else key}: {source['reason']}"
                           for key, source in self.sources.items() if source["state"] == CLOSED]

    def summary(self, limit: int) -> str:
        """The notebook in at most `limit` characters: what must never go first, the rest while it fits."""
        lines = [f"Goal: {self.goal or '(none yet)'}", f"Success check: {self.check or '(none yet)'}"]
        if self.next_step:
            lines.append(f"Next step: {self.next_step}")
        if self.causal:
            from engine.agents.reasoning import causal
            apart = causal.tells_apart(self.hypotheses)
            lines += [causal.line(entry, apart) for entry in self.hypotheses if entry["status"] == OPEN]
        else:
            lines += [f"Open {entry['id']}: {entry['text']} -> predicts {entry['prediction']}"
                      for entry in self.hypotheses if entry["status"] == OPEN]
        branches = self.closed_branches()
        if branches:
            lines.append("Closed, do not retry: " + "; ".join(branches))
        lines += [f"{entry['id']} proven: {entry['text']}" for entry in self.hypotheses if entry["status"] == PROVEN]
        lines += [f"{entry['id']}: {entry['text']} ({entry['where']})" for entry in reversed(self.facts)]
        if self.sources:
            lines.append("Sources tried: " + ", ".join(self.sources))
        kept: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > limit:
                break
            kept.append(line)
            used += len(line) + 1
        left = len(lines) - len(kept)
        if left:
            kept.append(f"({left} more: investigation show)")
        return "\n".join(kept)

    def report(self, translate=None) -> str:
        """Proven, disproven and open, kept apart. translate(template, **params) localizes the headings; without it
        (the model's copy) they stay in English."""
        translate = translate or (lambda template, **params: template.format(**params))

        def bullets(items: list[str]) -> list[str]:
            shown = items[:REPORT_LIST_ITEMS] or [translate(REPORT_NONE)]
            more = len(items) - REPORT_LIST_ITEMS
            return [f"- {item}" for item in shown] + ([f"- (+{more})"] if more > 0 else [])

        proven = [f"{entry['id']} {entry['text']}: {entry['result']}" for entry in self.hypotheses
                  if entry["status"] == PROVEN]
        disproven = [f"{entry['id']} {entry['text']}: {entry['result']}"
                     + (f" ({entry['missing']})" if entry["missing"] else "") for entry in self.hypotheses
                     if entry["status"] == DISPROVEN]
        branch = translate(REPORT_CLOSED_BRANCH)
        disproven += [f"{branch}: {KINDS[key].label if key in KINDS else key}: {source['reason']}"
                      for key, source in self.sources.items() if source["state"] == CLOSED]
        still_open = [f"{entry['id']} {entry['text']} -> {entry['prediction']}" for entry in self.hypotheses
                      if entry["status"] == OPEN]
        if self.status == PROVEN:
            proven.insert(0, f"{self.goal}: {self.outcome}")
        elif self.status == DISPROVEN:
            disproven.insert(0, f"{self.goal}: {self.outcome}")
        if self.next_step:
            still_open.append(f"{translate(REPORT_NEXT)}: {self.next_step}")
        parts = [f"**{translate(REPORT_TITLE, goal=self.goal or '?')}**",
                 translate(REPORT_CHECK, check=self.check or translate(REPORT_NO_CHECK)),
                 f"**{translate(REPORT_PROVEN)}**", *bullets(proven),
                 f"**{translate(REPORT_DISPROVEN)}**", *bullets(disproven),
                 f"**{translate(REPORT_OPEN)}**", *bullets(still_open)]
        if self.facts:
            parts += [f"**{translate(REPORT_FACTS)}**",
                      *bullets([f"{entry['id']} {entry['text']} ({entry['where']})" for entry in self.facts])]
        return "\n".join(parts)

    def archived(self) -> list[str]:
        """The earlier reports with this one added, for the notebook that follows."""
        return (self.earlier + [self.report()])[-MAX_EARLIER:]
