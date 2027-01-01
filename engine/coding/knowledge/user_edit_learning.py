"""
Learning from the user's own edits of CarlEgid's lines (agent.learn_from_user_edits, off by default;
docs/CODING_REVIEW_2026-10-12.md B5, TODO I209).

At the end of a coding turn the text CarlEgid left in each file it changed is remembered next to the chat's restore
points (data/checkpoints/<chat>/user_edits.json), with the line ranges it wrote (the turn's diff against the restore
point). At the start of the next coding turn of the chat in the same project:

  - a remembered file whose lines written by CarlEgid were rewritten on disk (by the user, in an editor) gives a
    one-line note of this turn ("read it again, keep the user's version") and, after the turn, ONE side call to the
    auxiliary model that summarises the style delta; a general preference becomes a Decisions knowledge proposal
    (confirm-only: nothing is written into the project without the user's OK);
  - a remembered file whose restore point was undone (undo_changes or the Undo button: reverts.json) and that the new
    request names again gives an Incidents proposal (no model call) and a note;
  - a file back to its exact original text (git checkout, an undo elsewhere) teaches nothing; lines the user only
    added next to CarlEgid's are not a rewrite (the remembered ranges follow them);
  - changes CarlEgid made itself are never taken for the user's: a remembered file it changed again in a later turn
    that did not remember it (a stopped or failed turn, the setting off then) is recorded in that turn's restore
    point, and a file it changed in a turn without the edit tools (a formatter or sed run as a command) is followed
    at the end of that turn; in both cases the remembered ranges follow the text and nothing is reported. A file
    CarlEgid edits again keeps its earlier lines next to the new ones.

The style delta goes to Decisions, not Conventions: Conventions is a generated section, regenerated from the code, so
an entry appended there would be lost at the next generation (proposals.propose_entry accepts appended sections only).

With the setting off nothing here runs and nothing is stored: every turn is byte-identical to before.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.service_views import ChatMemory, ModelAccess, PermissionsSandbox, TurnReview

logger = logging.getLogger(__name__)

STORE_FILE = "user_edits.json"
MAX_FILES = 20                     # files remembered per chat (the newest)
MAX_FILE_BYTES = 200_000           # larger files are not remembered
MAX_REQUEST_CHARS = 160
MAX_EXCERPT_CHARS = 1200           # of one file's rewritten lines, in the side call
MAX_PROMPT_FILES = 3               # files described in the one side call
MAX_SUMMARY_CHARS = 300
# Changed regions longer than this (lines, after the common start and end are set aside) count as one block replaced
# instead of a line diff: the diff is quadratic there (an every-other-line rewrite of 5,500 lines took 2.3 s)
MAX_DIFF_LINES = 600
NONE_ANSWER = "NONE"

Ask = Callable[[str], Awaitable[str]]

STYLE_PROMPT = (
    "An AI coding assistant wrote some lines; afterwards the user rewrote them by hand. Below, for each file, the "
    "assistant's lines (-) and the user's version (+).\n\n{hunks}\n\n"
    "In one or two short sentences, state the general coding preference the user's rewrite shows (naming, error "
    "handling, structure, comments, formatting, libraries), written as a rule for future code, for example: "
    "\"Prefer guard clauses to try/except for expected cases; no comments that restate the code.\" "
    f"If the rewrite is only a bug fix, new functionality or a one-off change with no general preference, answer "
    f"exactly {NONE_ANSWER}."
)


@dataclass
class Rewrite:
    """Lines CarlEgid wrote that the user rewrote afterwards."""
    path: str
    rel: str
    request: str
    lines: int                     # lines of CarlEgid's that were replaced or deleted
    excerpt: str                   # "- old" / "+ new" lines, capped


@dataclass
class Undone:
    """A change of CarlEgid's undone by the user, whose file the new request names again."""
    path: str
    rel: str
    request: str


@dataclass
class Observation:
    rewrites: list[Rewrite] = field(default_factory=list)
    undone: list[Undone] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.rewrites or self.undone)

    def note(self) -> str:
        """The one-line note(s) of this turn ("" when nothing was observed)."""
        lines = []
        if self.rewrites:
            names = ", ".join(item.rel for item in self.rewrites)
            lines.append(f"Since your last turn the user rewrote lines you had written in {names}: read them again "
                         "before editing, keep the user's version and follow its style.")
        if self.undone:
            names = ", ".join(item.rel for item in self.undone)
            request = self.undone[0].request
            lines.append(f"The user undid your previous change to {names}"
                         + (f" (made for \"{request}\")" if request else "")
                         + ": do not repeat that approach.")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Store (data/checkpoints/<chat>/user_edits.json)
# --------------------------------------------------------------------------- #

def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load(folder: Path) -> dict:
    try:
        data = json.loads((Path(folder) / STORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"files": {}}
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        return {"files": {}}
    return data


def _save(folder: Path, data: dict) -> None:
    from engine.core.atomic_write import atomic_write

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write(folder / STORE_FILE, json.dumps(data))


def _text(data: bytes | None) -> str | None:
    """UTF-8 text of a file's bytes; None when it is not text or too large."""
    if data is None or len(data) > MAX_FILE_BYTES or b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read(path: Path) -> bytes | None:
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def opcodes(old: list[str], new: list[str]) -> list[tuple[str, int, int, int, int]]:
    """difflib opcodes of two line lists, bounded: the common start and end first, then a line diff of the middle only
    when it is at most MAX_DIFF_LINES long (else the middle is one "replace")."""
    start, limit = 0, min(len(old), len(new))
    while start < limit and old[start] == new[start]:
        start += 1
    end = 0
    while end < limit - start and old[len(old) - 1 - end] == new[len(new) - 1 - end]:
        end += 1
    old_end, new_end = len(old) - end, len(new) - end
    codes: list[tuple[str, int, int, int, int]] = [("equal", 0, start, 0, start)] if start else []
    if max(old_end - start, new_end - start) > MAX_DIFF_LINES:
        codes.append(("replace", start, old_end, start, new_end))
    elif old_end > start or new_end > start:
        matcher = difflib.SequenceMatcher(None, old[start:old_end], new[start:new_end], autojunk=False)
        codes += [(tag, i1 + start, i2 + start, j1 + start, j2 + start) for tag, i1, i2, j1, j2 in matcher.get_opcodes()]
    if end:
        codes.append(("equal", old_end, len(old), new_end, len(new)))
    return codes


def written_ranges(original: str | None, written: str) -> list[list[int]]:
    """Line ranges [start, end) (0-based) of `written` that CarlEgid added or changed against the original."""
    new_lines = written.splitlines()
    if original is None:
        return [[0, len(new_lines)]] if new_lines else []
    return [[j1, j2] for tag, _i1, _i2, j1, j2 in opcodes(original.splitlines(), new_lines)
            if tag in ("replace", "insert") and j2 > j1]


def remember_written(folder: Path, project_root: Path, files: list[tuple[Path, bytes | None]], checkpoint: int | None,
                     request: str, now: str | None = None) -> int:
    """
    End of a coding turn: remembers the text CarlEgid left in each changed file (files: (path, original bytes; None =
    the file was new)). Returns how many files are remembered now for them.
    """
    data = _load(folder)
    known: dict = data["files"]
    now = now or datetime.now().isoformat(timespec="seconds")
    remembered = 0
    for path, original in files:
        key = str(Path(path).resolve())
        before = known.pop(key, None)
        current = _read(Path(key))
        text = _text(current)
        if text is None:
            continue
        original_text = _text(original) if original is not None else None
        if original is not None and original_text is None:
            continue                                    # the original was not text: nothing to compare later
        ranges = written_ranges(original_text, text)
        if isinstance(before, dict) and original is not None and before.get("sha") == _sha(original):
            # CarlEgid edited a file it had already written: its earlier lines still there stay its own
            lines = {line for start, end in ranges for line in range(start, end)}
            lines.update(line for start, end in _compare(before, text)[2] for line in range(start, end))
            ranges = _ranges_of(sorted(lines))
        if not ranges:
            continue
        known[key] = {"root": str(Path(project_root).resolve()), "checkpoint": checkpoint, "at": now,
                      "request": " ".join(str(request or "").split())[:MAX_REQUEST_CHARS], "text": text,
                      "sha": _sha(current), "original_sha": _sha(original) if original is not None else None,
                      "ranges": ranges}
        remembered += 1
    data["files"] = dict(list(known.items())[-MAX_FILES:])
    _save(folder, data)
    return remembered


# --------------------------------------------------------------------------- #
# Start of the next coding turn
# --------------------------------------------------------------------------- #

def _inside(path: str, root: Path) -> bool:
    try:
        Path(path).relative_to(root)
        return True
    except ValueError:
        return False


def _rel(path: str, root: Path) -> str:
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return Path(path).name


def names_file(user_text: str, rel: str) -> bool:
    """The request names the file: its path relative to the project, or its file name as a word."""
    text = str(user_text or "")
    return any(re.search(rf"(?<![\w./]){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None
               for name in {rel, Path(rel).name} if name)


def _undone_at(entry: dict, reverts: list[dict]) -> bool:
    """The entry's restore point was undone after the entry was written (point numbers are reused after an undo)."""
    number = entry.get("checkpoint")
    if number is None:
        return False
    return any(item.get("number") == number and str(item.get("reverted_at") or "") >= str(entry.get("at") or "")
               for item in reverts if isinstance(item, dict))


def _compare(entry: dict, now_text: str) -> tuple[int, str, list[list[int]]]:
    """(lines of CarlEgid's rewritten, excerpt of the rewrite, CarlEgid's ranges mapped onto the current text)."""
    old_lines, new_lines = str(entry.get("text") or "").splitlines(), now_text.splitlines()
    ranges = [(int(a), int(b)) for a, b in entry.get("ranges") or []]
    mine = set()
    for start, end in ranges:
        mine.update(range(start, end))
    rewritten, excerpt, mapped = 0, [], set()
    for tag, i1, i2, j1, j2 in opcodes(old_lines, new_lines):
        if tag == "equal":
            mapped.update(j1 + (i - i1) for i in range(i1, i2) if i in mine)
            continue
        touched = [i for i in range(i1, i2) if i in mine]
        if tag in ("replace", "delete") and touched:
            rewritten += len(touched)
            if len("\n".join(excerpt)) < MAX_EXCERPT_CHARS:
                excerpt += [f"- {line}" for line in old_lines[i1:i2][:40]] + [f"+ {line}" for line in new_lines[j1:j2][:40]]
    return rewritten, "\n".join(excerpt)[:MAX_EXCERPT_CHARS], _ranges_of(sorted(mapped))


def _ranges_of(lines: list[int]) -> list[list[int]]:
    ranges: list[list[int]] = []
    for line in lines:
        if ranges and ranges[-1][1] == line:
            ranges[-1][1] = line + 1
        else:
            ranges.append([line, line + 1])
    return ranges


def _changed_later(entry: dict, key: str, points: list[dict]) -> bool:
    """The file is recorded in a restore point newer than the entry's: CarlEgid changed it again in a turn that did
    not remember it (stopped, failed, the setting off then). Point numbers above the entry's are all newer: an undo
    that frees a number also undoes the entry's own point."""
    number = entry.get("checkpoint")
    if number is None:
        return False
    return any(isinstance(point, dict) and isinstance(point.get("id"), int) and point["id"] > number
               and key in (point.get("files") or ()) for point in points)


def _follow(known: dict, key: str, entry: dict, current: bytes | None) -> None:
    """The file changed, not by the user (or not only): CarlEgid's lines still there are followed, nothing reported;
    the entry goes when none is left, the file is gone or back to its original, or it is no longer text."""
    text = _text(current)
    if text is None or _sha(current) == entry.get("original_sha"):
        known.pop(key, None)
        return
    mapped = _compare(entry, text)[2]
    if mapped:
        entry.update(text=text, sha=_sha(current), ranges=mapped)
    else:
        known.pop(key, None)


def follow_own_changes(folder: Path, project_root: Path, edited: set[str]) -> int:
    """
    End of a coding turn, before remember_written: remembered files of the project that changed during the turn
    without the edit tools (a formatter or a sed run as a command, other tools) are followed, so that the next turn
    does not take CarlEgid's own change for the user's. `edited`: resolved paths of the files the edit tools changed
    (remember_written handles them). Returns how many entries were followed or dropped.
    """
    root = Path(project_root).resolve()
    data = _load(folder)
    known: dict = data["files"]
    followed = 0
    for key in list(known):
        entry = known[key]
        if key in edited or not isinstance(entry, dict) or not _inside(key, root):
            continue
        current = _read(Path(key))
        if current is not None and _sha(current) == entry.get("sha"):
            continue
        _follow(known, key, entry, current)
        followed += 1
    if followed:
        _save(folder, data)
    return followed


def observe(folder: Path, project_root: Path, reverts: list[dict], user_text: str,
            points: list[dict] | None = None) -> Observation:
    """
    Start of a coding turn: what the user did to the lines CarlEgid wrote in this project since its last turns.
    Each rewrite and undo is reported once (the entry is dropped); an unchanged file stays remembered.
    points: the chat's restore points (CheckpointStore.list); a file recorded in a point newer than its entry was
    changed by CarlEgid again, so its differences are followed, never reported.
    """
    root = Path(project_root).resolve()
    data = _load(folder)
    known: dict = data["files"]
    observation = Observation()
    changed = False
    for key in list(known):
        entry = known[key]
        if not isinstance(entry, dict) or not _inside(key, root):
            continue
        rel = _rel(key, root)
        if _undone_at(entry, reverts):
            known.pop(key)
            changed = True
            if names_file(user_text, rel):
                observation.undone.append(Undone(key, rel, str(entry.get("request") or "")))
            continue
        current = _read(Path(key))
        if current is None:                             # deleted: nothing to learn from
            known.pop(key)
            changed = True
            continue
        if _sha(current) == entry.get("sha"):           # untouched: stays remembered
            continue
        if _changed_later(entry, key, points or []):    # CarlEgid's own later change: followed, not reported
            _follow(known, key, entry, current)
            changed = True
            continue
        text = _text(current)
        if text is None or _sha(current) == entry.get("original_sha"):
            known.pop(key)                              # back to the original, or no longer text
            changed = True
            continue
        rewritten, excerpt, mapped = _compare(entry, text)
        changed = True
        if rewritten:
            known.pop(key)
            observation.rewrites.append(Rewrite(key, rel, str(entry.get("request") or ""), rewritten, excerpt))
        elif mapped:                                    # the user added lines elsewhere: CarlEgid's lines follow
            entry.update(text=text, sha=_sha(current), ranges=mapped)
        else:
            known.pop(key)
    if changed:
        _save(folder, data)
    return observation


# --------------------------------------------------------------------------- #
# Proposals (after the turn)
# --------------------------------------------------------------------------- #

def style_prompt(rewrites: list[Rewrite]) -> str:
    hunks = "\n\n".join(f"File {item.rel}:\n{item.excerpt}" for item in rewrites[:MAX_PROMPT_FILES])
    return STYLE_PROMPT.format(hunks=hunks)


def parse_summary(answer: str) -> str | None:
    """The preference in the side call's answer; None when the model saw none."""
    text = " ".join(str(answer or "").split()).strip().strip('"')
    if not text or text.upper().startswith(NONE_ANSWER):
        return None
    return text[:MAX_SUMMARY_CHARS]


async def summarise(ask: Ask, rewrites: list[Rewrite]) -> str | None:
    """ONE side call for all the rewritten files."""
    if not rewrites:
        return None
    try:
        return parse_summary(await ask(style_prompt(rewrites)))
    except Exception as exc:                                # a help: never breaks anything
        logger.warning("Style of the user's edits not summarised: %s", exc)
        return None


async def propose_undone(services: ChatMemory, root: Path, observation: Observation, user_text: str, user_id: str | None,
                         conversation_id: str | None, emit=None) -> dict | None:
    """The undone change named again by the new request -> one Incidents proposal (no model call)."""
    if not observation.undone:
        return None
    from engine.coding.knowledge.proposals import propose_entry

    names = ", ".join(item.rel for item in observation.undone[:3])
    before = observation.undone[0].request
    request = " ".join(str(user_text or "").split())[:120]
    text = (f"{date.today().isoformat()}: the user undid CarlEgid's change to {names}"
            + (f" (made for \"{before}\")" if before else "") + f" and asked again: \"{request}\".")
    return await propose_entry(services, root, "Incidents", text, user_id, conversation_id, emit,
                               reason="change undone by the user")


async def propose_style(services: ChatMemory, root: Path, observation: Observation, ask: Ask, user_id: str | None,
                        conversation_id: str | None, emit=None) -> dict | None:
    """The user's rewrites of CarlEgid's lines -> one side call -> one Decisions proposal (None when no preference)."""
    summary = await summarise(ask, observation.rewrites)
    if not summary:
        return None
    from engine.coding.knowledge.proposals import propose_entry

    names = ", ".join(item.rel for item in observation.rewrites[:MAX_PROMPT_FILES])
    text = f"{date.today().isoformat()}: from the user's own edit of {names}: {summary}"
    return await propose_entry(services, root, "Decisions", text, user_id, conversation_id, emit,
                               reason="learned from the user's edit")


def aux_ask(services: ModelAccess, main_model: str | None) -> Ask:
    """The side call on the auxiliary model, as the lessons use it (it waits for the chat to be quiet)."""
    aux = services.settings.ollama.title_model

    async def call(model: str, prompt: str) -> str:
        reply = await services.ollama.chat(model, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.2})
        return str((reply or {}).get("content") or "")

    async def ask(prompt: str) -> str:
        residency = getattr(services, "residency", None)
        if residency is None:
            return await call(aux, prompt)

        async def run(choice) -> str:
            return await call(choice.model, prompt)

        return await residency.run_aux(aux, run, main_model=main_model, yields=True) or ""

    return ask


# --------------------------------------------------------------------------- #
# Turn wiring (called only with agent.learn_from_user_edits on)
# --------------------------------------------------------------------------- #

def at_turn_start(services: PermissionsSandbox, conversation_id: str, project_root: Path, user_text: str) -> Observation | None:
    """What the user did since the last coding turn of the chat (None when nothing)."""
    checkpoints = services.checkpoints
    try:
        observation = observe(checkpoints.chat_folder(conversation_id), project_root,
                              checkpoints.reverts(conversation_id), user_text, checkpoints.list(conversation_id))
    except Exception as exc:                                # a help: never breaks the turn
        logger.warning("User edits not observed: %s", exc)
        return None
    return observation or None


def remember_turn(services: PermissionsSandbox, conversation_id: str, project_root: Path, modified_files, user_text: str) -> int:
    """Remembers what CarlEgid wrote in this turn (the files changed by the edit tools, with their restore point)."""
    checkpoints = services.checkpoints
    try:
        folder = checkpoints.chat_folder(conversation_id)
        files = []
        for path in dict.fromkeys(Path(p) for p in modified_files or []):
            known, original = checkpoints.turn_original(conversation_id, path)
            if known:
                files.append((path, original))
        # every other remembered file changed in this turn was changed by CarlEgid too (commands, other tools)
        follow_own_changes(folder, project_root, {str(path.resolve()) for path, _original in files})
        if not files:
            return 0
        return remember_written(folder, project_root, files,
                                checkpoints.turn_number(conversation_id), user_text)
    except Exception as exc:                                # a help: never breaks the turn
        logger.warning("Lines written by CarlEgid not remembered: %s", exc)
        return 0


async def after_turn(services: TurnReview, conversation_id: str, project_root: Path, observation: Observation | None,
                     modified_files, user_text: str, user_id: str | None, ask: Ask, emit=None, spawn=None) -> None:
    """
    End of a coding turn: the Incidents proposal of an undone change (now, its card with this answer), the style side
    call and its Decisions proposal (in the background through spawn: it waits for the chat to be quiet, the card is
    stored with the last answer), then what this turn wrote is remembered for the next one.
    """
    import asyncio

    if observation is not None:
        try:
            await propose_undone(services, project_root, observation, user_text, user_id, conversation_id, emit)
        except Exception as exc:                            # a help: never breaks the turn
            logger.warning("Incidents proposal of an undone change not created: %s", exc)
        if observation.rewrites:
            job = propose_style(services, project_root, observation, ask, user_id, conversation_id)
            if spawn is not None:
                spawn(job)
            else:
                await job
    await asyncio.to_thread(remember_turn, services, conversation_id, project_root, modified_files, user_text)
