"""
Live end-to-end smoke test of CarlEgid: talks to a RUNNING engine over its HTTP API exactly like the web
interface does (interface/js/api/engine_client.js, interface/js/chat_controller.js) and checks that
multi-turn conversations keep working through everything that adds data to messages (cards, files,
branches, variants, stop, reconnection, plan mode, temporary and shared chats).

Why: a bug once made the SECOND message of every chat crash (file-less cards were treated as files when
the history was rebuilt). Unit tests of single functions did not catch it; a real two-turn chat would have.

Scenarios (each in its own new chat, deleted at the end unless --keep):
  1  three questions in a row, follow-up suggestions requested between turns (suggestions card)
  2  a text file and a PNG uploaded and asked about, then a second question
  3  a turn that uses a card-producing tool (update_todos in a throw-away project folder), then a second question
  4  edit of the last user message (branch), regeneration of the answer (variant), then one more question
  5  stop in the middle of an answer, then a new question in the same chat
  6  reconnection to an answer in progress (resume stream): same final answer as the original stream
  7  plan mode: a turn that should produce a plan card, then a normal turn
  8  temporary chat (two turns, not listed in the history) and the read-only shared link of a chat
  9  the Python SDK (carlegid_sdk, scripts/release/smoke_sdk.py): version check, session, structured answer, tool

Every turn is checked for: HTTP status 200, no "error" events, the stream ending with "done", a non-empty
final answer; after every turn the history endpoint must agree (number of user messages, last answer saved);
every scenario fails when data/logs/engine.log gained ERROR lines meanwhile. Cards depend on the model's
choices: when one is not produced the scenario stays PASS with a note (the follow-up turn is still checked).

Usage (the engine must be running; short prompts, a few minutes on a slow machine):
    python scripts/release/smoke_live.py                               # all scenarios, the engine's fast model
    python scripts/release/smoke_live.py --scenario 1 --model qwen3.5:4b
    python scripts/release/smoke_live.py --scenario 2,5 --json --keep
    python scripts/release/smoke_live.py --engine https://127.0.0.1:8780 --log data/logs/engine.log

Exit code: 0 when no scenario failed (SKIP is not a failure), 1 otherwise, 2 when the engine is unreachable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import struct
import sys
import tempfile
import threading
import time
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_DIR / "integrations" / "cli"), str(Path(__file__).resolve().parent)]

from carlegid_cli.client import EngineClient, EngineError, default_engine_url, default_token  # noqa: E402
from smoke_ledger import ChatLedger, sweep_ledger  # noqa: E402,F401  (the ledger of the test chats, re-exported)

SMOKE_TITLE = "CarlEgid smoke test"
SMOKE_FOLDER_PREFIX = "carlegid-smoke-"
# Ids of the chats the test scripts created and did not delete yet (a run cut short is swept by the next one)
LEDGER_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "carlegid"
SMOKE_LEDGER = LEDGER_DIR / "smoke_live_chats.json"
SCENARIOS: dict[int, str] = {
    1: "Three turns + follow-up suggestions",
    2: "Uploaded text file and image",
    3: "Tool card (todo list) + follow-up",
    4: "Edit (branch) + regenerate + continue",
    5: "Stop mid-stream + continue",
    6: "Reconnect to a running turn",
    7: "Plan mode + normal turn",
    8: "Temporary chat + shared link",
    9: "Python SDK (carlegid_sdk)",
}
ERROR_LINE = re.compile(r"\|\s*(ERROR|CRITICAL)\s*\||^Traceback \(most recent call last\)")
ALLOWED_TOOLS = {"update_todos", "web_search", "fetch_webpage"}    # permission dialogs answered "allow once"
CARD_KINDS = {"suggestions", "sources", "todos", "verification", "arena", "plan", "preview", "choices"}


# --------------------------------------------------------------------------- #
# Transport: how the requests reach the engine (HTTP for real, TestClient in the tests)
# --------------------------------------------------------------------------- #

class Transport(Protocol):
    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        """JSON request; returns (status, decoded body). Never raises for HTTP errors."""

    def upload(self, conversation_id: str, name: str, data: bytes, mime: str) -> tuple[int, Any]:
        """Multipart upload to /api/files/upload."""

    def stream(self, method: str, path: str, body: Any = None,
               on_event: Callable[[dict], None] | None = None) -> tuple[int, list[dict], str]:
        """SSE request; returns (status, events, error detail). on_event is called for every event as it arrives."""


def parse_sse_lines(lines, on_event: Callable[[dict], None] | None = None) -> list[dict]:
    """Events of a Server-Sent Events body given line by line (str or bytes)."""
    events: list[dict] = []
    data_lines: list[str] = []

    def flush() -> None:
        if not data_lines:
            return
        try:
            event = json.loads("\n".join(data_lines))
        except ValueError:
            event = None
        data_lines.clear()
        if isinstance(event, dict):
            events.append(event)
            if on_event:
                on_event(event)

    for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).rstrip("\r\n")
        if line.startswith("data:"):
            value = line[5:]
            data_lines.append(value[1:] if value.startswith(" ") else value)
        elif not line:
            flush()
    flush()
    return events


class HttpTransport:
    """The real engine over HTTP(S), with the CLI client (same authentication: loopback or CARLEGID_TOKEN)."""

    def __init__(self, base_url: str, token: str | None = None, timeout: float = 60.0, turn_timeout: float = 900.0):
        self.client = EngineClient(base_url, token=token, timeout=timeout)
        self.timeout = timeout
        self.turn_timeout = turn_timeout

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        try:
            with self.client._open(method, path, body, timeout=self.timeout) as response:
                raw = response.read()
                status = response.status
        except EngineError as exc:
            return exc.status, {"detail": exc.detail}
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            return status, raw.decode("utf-8", "replace")

    def upload(self, conversation_id: str, name: str, data: bytes, mime: str) -> tuple[int, Any]:
        import urllib.error
        import urllib.request

        boundary = f"----carlegid-smoke-{uuid.uuid4().hex}"
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"conversation_id\"\r\n\r\n{conversation_id}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "carlegid-smoke"}
        if self.client.token:
            headers["Authorization"] = f"Bearer {self.client.token}"
        request = urllib.request.Request(self.client.base_url + "/api/files/upload", data=body, method="POST",
                                         headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=self.client._ssl) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            return exc.code, {"detail": exc.read().decode("utf-8", "replace")[:300]}
        except (urllib.error.URLError, OSError) as exc:
            return 0, {"detail": str(exc)}

    def stream(self, method: str, path: str, body: Any = None,
               on_event: Callable[[dict], None] | None = None) -> tuple[int, list[dict], str]:
        try:
            response = self.client._open(method, path, body, timeout=self.turn_timeout)
        except EngineError as exc:
            return exc.status, [], exc.detail
        try:
            with response:
                return response.status, parse_sse_lines(response, on_event), ""
        except Exception as exc:                       # noqa: BLE001 - connection dropped / read timeout
            return 0, [], f"stream broken: {type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- #
# Engine log watch
# --------------------------------------------------------------------------- #

class LogWatch:
    """New ERROR/CRITICAL lines and tracebacks written to the engine log since mark()."""

    def __init__(self, path: Path | None):
        self.path = path
        self.offset = 0

    @property
    def available(self) -> bool:
        return bool(self.path) and self.path.is_file()

    def mark(self) -> None:
        self.offset = self.path.stat().st_size if self.available else 0

    def new_errors(self) -> list[str]:
        if not self.available:
            return []
        size = self.path.stat().st_size
        if size < self.offset:                         # log rotated / truncated: read it all
            self.offset = 0
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            text = handle.read().decode("utf-8", "replace")
        self.offset = size
        return [line.strip() for line in text.splitlines() if ERROR_LINE.search(line)]


def engine_log_path() -> Path:
    """data/logs/engine.log of the engine, from the data folder in the settings (CARLEGID_CONFIG or config/)."""
    data_dir = "data"
    settings_file = Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_DIR / "config" / "settings.yaml")
    try:
        import yaml
        data_dir = ((yaml.safe_load(settings_file.read_text(encoding="utf-8")) or {}).get("paths") or {}).get("data_dir") or data_dir
    except Exception:                                  # noqa: BLE001 - no PyYAML / no file: the default folder
        pass
    path = Path(os.path.expanduser(str(data_dir)))
    return (path if path.is_absolute() else PROJECT_DIR / path) / "logs" / "engine.log"


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

@dataclass
class ScenarioResult:
    number: int
    name: str
    status: str = "PASS"                     # PASS | FAIL | SKIP
    seconds: float = 0.0
    checks: int = 0
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        self.checks += 1
        if not ok:
            self.failures.append(f"{label}{': ' + detail if detail else ''}")
            self.status = "FAIL"
        return ok

    def note(self, text: str) -> None:
        self.notes.append(text)

    def skip(self, reason: str) -> None:
        if self.status != "FAIL":
            self.status = "SKIP"
        self.notes.append(f"skipped: {reason}")

    def to_dict(self) -> dict:
        return {"scenario": self.number, "name": self.name, "status": self.status, "seconds": round(self.seconds, 1),
                "checks": self.checks, "failures": self.failures, "notes": self.notes}


class ScenarioAbort(Exception):
    """A check that the rest of the scenario depends on failed."""


@dataclass
class Turn:
    status: int
    events: list[dict]
    detail: str = ""

    @property
    def errors(self) -> list[str]:
        return [str(e.get("text") or e) for e in self.events if e.get("type") == "error"]

    @property
    def done(self) -> bool:
        return any(e.get("type") == "done" for e in self.events)

    @property
    def answer(self) -> str:
        """Text of the final answer: the last non-empty message_end, otherwise the tokens of the last segment."""
        for event in reversed(self.events):
            if event.get("type") == "message_end":
                content = ((event.get("message") or {}).get("content") or "").strip()
                if content:
                    return content
        tokens: list[str] = []
        for event in self.events:
            if event.get("type") == "message_start":
                tokens = []
            elif event.get("type") == "token":
                tokens.append(str(event.get("text") or ""))
        return "".join(tokens).strip()

    def kinds(self, event_type: str) -> list[dict]:
        return [e for e in self.events if e.get("type") == event_type]


# --------------------------------------------------------------------------- #
# Smoke runner
# --------------------------------------------------------------------------- #

def tiny_png(width: int = 16, height: int = 16, rgb: tuple[int, int, int] = (220, 30, 30)) -> bytes:
    """A small solid-color PNG made in memory (no imaging library)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + bytes(rgb) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))


@dataclass
class SmokeOptions:
    model: str
    effort: str = "fast"
    keep: bool = False
    language: str = "en"
    busy_wait: float = 120.0          # seconds to wait for a turn to start (model loading on a slow machine)
    stop_wait: float = 90.0           # seconds to wait for the first token before pressing Stop anyway
    poll: float = 0.25
    turn_timeout: float = 900.0


class Smoke:
    def __init__(self, transport: Transport, options: SmokeOptions, log: LogWatch | None = None,
                 ledger: ChatLedger | None = None):
        self.t = transport
        self.o = options
        self.log = log or LogWatch(None)
        self.created: list[str] = []
        self.folders: list[Path] = []
        self.ledger = ledger or ChatLedger()

    # -- helpers ------------------------------------------------------------

    def new_chat(self, result: ScenarioResult, temporary: bool = False) -> str:
        # Named chats: recognisable in the list and swept by sweep_leftovers() if a run is ever cut short
        status, body = self.t.call("POST", "/api/conversations", {"model": self.o.model, "temporary": temporary,
                                                                   "title": SMOKE_TITLE})
        if not result.check(status == 200 and isinstance(body, dict) and body.get("id"), "create chat", f"HTTP {status} {body}"):
            raise ScenarioAbort
        self.created.append(body["id"])
        if not self.o.keep:
            self.ledger.add(body["id"])
        return body["id"]

    def body(self, conversation_id: str, message: str, **extra) -> dict:
        payload = {"conversation_id": conversation_id, "message": message, "attachment_ids": [], "model": self.o.model,
                   "think": False, "effort": self.o.effort, "language": self.o.language, "computer_access": True,
                   "full_access": False, "plan_mode": False, "regenerate": False, "edit_message_id": None,
                   # Throw-away projects and secrets never become memories; the self's tell-once lines stay untold
                   "freeze_memory": True, "self_note": False}
        payload.update(extra)
        return payload

    def send(self, conversation_id: str, message: str, on_event: Callable[[dict], None] | None = None, **extra) -> Turn:
        def handle(event: dict) -> None:
            if event.get("type") == "permission_request" and event.get("request_id"):
                # Unattended run: the read-only card tools are allowed once, everything else is denied
                decision = "allow_once" if event.get("tool") in ALLOWED_TOOLS else "deny"
                self.t.call("POST", f"/api/permissions/{event['request_id']}", {"decision": decision})
            if on_event:
                on_event(event)
        status, events, detail = self.t.stream("POST", "/api/chat", self.body(conversation_id, message, **extra), handle)
        return Turn(status, events, detail)

    def check_turn(self, result: ScenarioResult, turn: Turn, label: str, need_answer: bool = True) -> bool:
        ok = result.check(turn.status == 200, f"{label}: HTTP status", f"{turn.status} {turn.detail}")
        ok &= result.check(not turn.errors, f"{label}: error events", "; ".join(turn.errors)[:400])
        ok &= result.check(turn.done, f"{label}: stream ended with 'done'", turn.detail)
        if need_answer:
            ok &= result.check(bool(turn.answer), f"{label}: non-empty answer")
        return ok

    def history(self, result: ScenarioResult, conversation_id: str, users: int, label: str,
                need_answer: bool = True) -> list[dict]:
        status, body = self.t.call("GET", f"/api/conversations/{conversation_id}")
        if not result.check(status == 200 and isinstance(body, dict), f"{label}: history HTTP status", f"{status} {body}"):
            return []
        messages = body.get("messages") or []
        user_count = sum(1 for m in messages if m.get("role") == "user")
        result.check(user_count == users, f"{label}: user messages in history", f"expected {users}, found {user_count}")
        seqs = [m.get("seq") for m in messages]
        result.check(all(isinstance(s, int) for s in seqs) and seqs == sorted(set(seqs)),
                     f"{label}: history order", f"seq {seqs}")
        if need_answer:
            last = messages[-1] if messages else {}
            result.check(last.get("role") == "assistant" and bool((last.get("content") or "").strip()),
                         f"{label}: last answer saved", f"last message role={last.get('role')!r}")
        return messages

    @staticmethod
    def cards(messages: list[dict]) -> list[str]:
        return [a.get("kind") for m in messages for a in (m.get("attachments") or []) if a.get("kind") in CARD_KINDS]

    def wait_busy(self, conversation_id: str) -> bool:
        deadline = time.monotonic() + self.o.busy_wait
        while time.monotonic() < deadline:
            status, body = self.t.call("GET", f"/api/chat/{conversation_id}/busy")
            if status == 200 and isinstance(body, dict) and body.get("busy"):
                return True
            time.sleep(self.o.poll)
        return False

    def in_background(self, conversation_id: str, message: str, on_event=None, **extra):
        """Starts a turn in a thread; returns (thread, holder) where holder['turn'] is filled at the end."""
        holder: dict[str, Turn] = {}

        def run() -> None:
            try:
                holder["turn"] = self.send(conversation_id, message, on_event=on_event, **extra)
            except Exception as exc:                   # noqa: BLE001 - reported as a failed turn
                holder["turn"] = Turn(0, [], f"{type(exc).__name__}: {exc}")

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, holder

    def finish(self, thread: threading.Thread, holder: dict) -> Turn:
        thread.join(self.o.turn_timeout)
        return holder.get("turn") or Turn(0, [], "turn did not finish in time")

    def cleanup(self) -> list[str]:
        problems = []
        if not self.o.keep:
            deleted = set()
            for conversation_id in self.created:
                status, body = self.t.call("DELETE", f"/api/conversations/{conversation_id}")
                if status not in (200, 404):
                    problems.append(f"chat {conversation_id} not deleted: HTTP {status} {body}")
                else:
                    deleted.add(conversation_id)
            self.ledger.forget(deleted)
            self.created.clear()
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)
        self.folders.clear()
        return problems

    def sweep_leftovers(self) -> int:
        """
        Deletes the chats left by an earlier run that was cut short (engine restarted, process killed). Without this
        the owner may continue a test chat by mistake. Only the chats this script created (their ids are in the
        ledger), never a user's chat with the same title or folder name.
        """
        if self.o.keep:
            return 0
        return sweep_ledger(self.t, self.ledger)

    def project_folder(self) -> Path:
        folder = Path(tempfile.mkdtemp(prefix=SMOKE_FOLDER_PREFIX))
        (folder / "README.md").write_text("# Tiny greeter\n\nA one-file tool that prints a greeting.\n", encoding="utf-8")
        (folder / "app.py").write_text('import sys\n\n\ndef main():\n    print("Hello,", sys.argv[1] if len(sys.argv) > 1 '
                                       'else "world")\n\n\nif __name__ == "__main__":\n    main()\n', encoding="utf-8")
        self.folders.append(folder)
        return folder

    def ask_suggestions(self, result: ScenarioResult, conversation_id: str, label: str) -> None:
        status, body = self.t.call("POST", f"/api/conversations/{conversation_id}/suggestions")
        if not result.check(status == 200 and isinstance(body, dict), f"{label}: suggestions HTTP status", f"{status} {body}"):
            return
        options = body.get("suggestions") or []
        if not options:
            result.note(f"{label}: the engine proposed no suggestions (short answer, residency, setting off, "
                        "or see 'Follow-up suggestions not generated' in the engine log)")
            return
        _, conversation = self.t.call("GET", f"/api/conversations/{conversation_id}")
        last = ((conversation or {}).get("messages") or [{}])[-1]
        result.check(any(a.get("kind") == "suggestions" for a in last.get("attachments") or []),
                     f"{label}: suggestions card saved on the answer")

    # -- scenarios ----------------------------------------------------------

    def scenario_1(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        questions = ["In two or three sentences, what is photosynthesis?",
                     "And why does it matter for animals? Answer in two sentences.",
                     "Summarise our conversation in one sentence."]
        for index, question in enumerate(questions, start=1):
            turn = self.send(cid, question)
            self.check_turn(r, turn, f"turn {index}")
            self.history(r, cid, index, f"turn {index}")
            if index < len(questions):
                self.ask_suggestions(r, cid, f"after turn {index}")

    def scenario_2(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        ids = []
        for name, data, mime in (("notes.txt", b"The secret code word is PINEAPPLE.\n", "text/plain"),
                                 ("square.png", tiny_png(), "image/png")):
            status, body = self.t.upload(cid, name, data, mime)
            if r.check(status == 200 and isinstance(body, dict) and body.get("id"), f"upload {name}", f"HTTP {status} {body}"):
                ids.append(body["id"])
        if len(ids) < 2:
            raise ScenarioAbort
        turn = self.send(cid, "Read the attached text file: what is the secret code word? "
                              "Also, what is the main color of the attached image? Answer briefly.", attachment_ids=ids)
        self.check_turn(r, turn, "turn 1 (with files)")
        messages = self.history(r, cid, 1, "turn 1")
        first_user = next((m for m in messages if m.get("role") == "user"), {})
        r.check(len(first_user.get("attachments") or []) == 2, "files saved on the user message",
                f"{len(first_user.get('attachments') or [])} attachments")
        if turn.answer and "pineapple" not in turn.answer.lower():
            r.note("the answer does not mention the code word PINEAPPLE (model quality, not a failure)")
        turn = self.send(cid, "Repeat only the secret code word.")
        self.check_turn(r, turn, "turn 2")
        self.history(r, cid, 2, "turn 2")

    def scenario_3(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        folder = self.project_folder()
        status, body = self.t.call("PATCH", f"/api/conversations/{cid}", {"code_folder": str(folder)})
        if not r.check(status == 200, "open the project folder", f"HTTP {status} {body}"):
            raise ScenarioAbort
        turn = self.send(cid, "Use the update_todos tool to write a two-item todo list (1: read README.md, "
                              "2: summarise it), then read README.md and tell me in one sentence what this project does.")
        self.check_turn(r, turn, "turn 1 (tool)")
        messages = self.history(r, cid, 1, "turn 1")
        kinds = sorted(set(self.cards(messages)))
        tools = sorted({e.get("name") for e in turn.kinds("tool_call")})
        r.note(f"tools called: {', '.join(tools) or 'none'}; cards: {', '.join(kinds) or 'none'}")
        asked = sorted({e.get("tool") for e in turn.kinds("permission_request")})
        if asked:
            r.note(f"permission dialogs (answered automatically): {', '.join(asked)}")
        if not kinds:
            r.note("no card was attached (the model did not use a card tool): the second turn is checked anyway")
        turn = self.send(cid, "Thanks. Which file did you read? Answer in one short sentence.")
        self.check_turn(r, turn, "turn 2")
        self.history(r, cid, 2, "turn 2")

    def scenario_4(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        for index, question in enumerate(["Name one primary color, in one sentence.", "Name another one."], start=1):
            self.check_turn(r, self.send(cid, question), f"turn {index}")
        messages = self.history(r, cid, 2, "before edit")
        last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
        if not r.check(last_user is not None, "last user message found"):
            raise ScenarioAbort
        edited = "Name a secondary color instead, in one sentence."
        self.check_turn(r, self.send(cid, edited, edit_message_id=last_user["id"]), "edit")
        messages = self.history(r, cid, 2, "after edit")
        users = [m for m in messages if m.get("role") == "user"]
        r.check(bool(users) and users[-1].get("content") == edited, "edited text is the last question",
                repr(users[-1].get("content") if users else None))
        if users and not users[-1].get("branches"):
            r.note("the edited message carries no branch info")
        self.check_turn(r, self.send(cid, "", regenerate=True), "regenerate")
        messages = self.history(r, cid, 2, "after regenerate")
        users = [m for m in messages if m.get("role") == "user"]
        if users:
            status, variants = self.t.call("GET", f"/api/conversations/{cid}/variants/{users[-1]['id']}")
            r.check(status == 200, "variants HTTP status", f"{status} {variants}")
            r.note(f"answer variants: {json.dumps(variants)[:120]}")
        self.check_turn(r, self.send(cid, "Thanks. Now name one warm color, in one sentence."), "turn after regenerate")
        self.history(r, cid, 3, "turn after regenerate")

    def scenario_5(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        first_token = threading.Event()
        thread, holder = self.in_background(
            cid, "Write a detailed story of about 600 words about a lighthouse keeper and a storm.",
            on_event=lambda e: first_token.set() if e.get("type") in ("token", "thinking") else None)
        if not r.check(self.wait_busy(cid), "turn started (busy)"):
            self.finish(thread, holder)
            raise ScenarioAbort
        if not first_token.wait(self.o.stop_wait):
            r.note("no token seen before pressing Stop (the stream may be buffered)")
        status, body = self.t.call("POST", f"/api/chat/{cid}/stop")
        r.check(status == 200, "stop HTTP status", f"{status} {body}")
        if status == 200 and not (body or {}).get("stopped"):
            r.note("the turn had already finished when Stop was pressed")
        turn = self.finish(thread, holder)
        self.check_turn(r, turn, "stopped turn", need_answer=False)
        r.check(not self.wait_idle(cid), "chat idle after stop")
        self.history(r, cid, 1, "after stop", need_answer=False)
        turn = self.send(cid, "Never mind. Just say hello in one short sentence.")
        self.check_turn(r, turn, "turn after stop")
        self.history(r, cid, 2, "turn after stop")

    def wait_idle(self, conversation_id: str) -> bool:
        """True when the chat is STILL busy after the wait (the stop did not take)."""
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status, body = self.t.call("GET", f"/api/chat/{conversation_id}/busy")
            if status == 200 and not (body or {}).get("busy"):
                return False
            time.sleep(self.o.poll)
        return True

    def scenario_6(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        thread, holder = self.in_background(cid, "Explain in about 120 words how a bicycle works.")
        if not r.check(self.wait_busy(cid), "turn started (busy)"):
            self.finish(thread, holder)
            raise ScenarioAbort
        status, events, detail = self.t.stream("GET", f"/api/chat/{cid}/stream")
        resumed = Turn(status, events, detail)
        original = self.finish(thread, holder)
        self.check_turn(r, original, "original stream")
        self.check_turn(r, resumed, "resumed stream", need_answer=False)
        messages = self.history(r, cid, 1, "after resume")
        if resumed.answer:
            r.check(resumed.answer == original.answer, "resumed answer equals the original one",
                    f"{resumed.answer[:80]!r} != {original.answer[:80]!r}")
        else:
            r.note("the turn ended before the reconnection: the resumed stream only carried 'done'")
        saved = (messages[-1].get("content") or "").strip() if messages else ""
        if saved and original.answer and saved != original.answer:
            r.note("the saved answer differs from the streamed one (post-processing)")
        turn = self.send(cid, "Thanks. In one sentence: what do the gears do?")
        self.check_turn(r, turn, "turn after resume")
        self.history(r, cid, 2, "turn after resume")

    def scenario_7(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r)
        folder = self.project_folder()
        status, body = self.t.call("PATCH", f"/api/conversations/{cid}", {"code_folder": str(folder), "plan_mode": True})
        if not r.check(status == 200, "plan mode on", f"HTTP {status} {body}"):
            raise ScenarioAbort
        turn = self.send(cid, "Plan, do not implement yet: how would you add a --shout option to app.py that prints "
                              "the greeting in upper case? Reply with a short numbered plan of three steps.", plan_mode=True)
        self.check_turn(r, turn, "plan turn")
        messages = self.history(r, cid, 1, "plan turn")
        if "plan" in self.cards(messages):
            r.note("plan card attached")
        else:
            r.note("no plan card (the answer did not look like a plan): the second turn is checked anyway")
        status, body = self.t.call("PATCH", f"/api/conversations/{cid}", {"plan_mode": False})
        r.check(status == 200, "plan mode off", f"HTTP {status} {body}")
        turn = self.send(cid, "Thanks. In one sentence, what does app.py print without arguments?")
        self.check_turn(r, turn, "normal turn")
        self.history(r, cid, 2, "normal turn")

    def scenario_8(self, r: ScenarioResult) -> None:
        cid = self.new_chat(r, temporary=True)
        for index, question in enumerate(["What is the capital of France? One sentence.",
                                          "And of Italy? One sentence."], start=1):
            self.check_turn(r, self.send(cid, question, temporary=True), f"temporary turn {index}")
            self.history(r, cid, index, f"temporary turn {index}")
        status, listed = self.t.call("GET", "/api/conversations")
        r.check(status == 200 and isinstance(listed, list) and all(c.get("id") != cid for c in listed),
                "temporary chat not listed in the history", f"HTTP {status}")

        shared_id = self.new_chat(r)
        question = "Name a planet of the solar system, in one sentence."
        self.check_turn(r, self.send(shared_id, question), "turn of the shared chat")
        messages = self.history(r, shared_id, 1, "turn of the shared chat")
        status, body = self.t.call("POST", f"/api/conversations/{shared_id}/share")
        if status in (404, 405) or not isinstance(body, dict) or not body.get("token"):
            r.note(f"shared links not available (HTTP {status}): shared view not checked")
            return
        token = body["token"]
        status, view = self.t.call("GET", f"/api/shared/{token}")
        if r.check(status == 200 and isinstance(view, dict), "shared view HTTP status", f"{status} {view}"):
            visible = view.get("messages") or []
            r.check(any(m.get("role") == "user" and m.get("content") == question for m in visible),
                    "shared view shows the question")
            answers = [m for m in messages if m.get("role") == "assistant" and (m.get("content") or "").strip()]
            r.check(sum(1 for m in visible if m.get("role") == "assistant") >= len(answers[-1:]),
                    "shared view shows the answer")
        status, _ = self.t.call("DELETE", f"/api/conversations/{shared_id}/share")
        r.check(status == 200, "share link revoked")
        status, _ = self.t.call("GET", f"/api/shared/{token}")
        r.check(status == 404, "revoked link no longer readable", f"HTTP {status}")

    def scenario_9(self, r: ScenarioResult) -> None:
        __import__("smoke_sdk").run(self, r)            # scripts/release/smoke_sdk.py

    # -- driver -------------------------------------------------------------

    def run(self, numbers: list[int], progress: Callable[[str], None] | None = None) -> list[ScenarioResult]:
        results = []
        swept = self.sweep_leftovers()
        if swept and progress:
            progress(f"removed {swept} chat(s) left by an earlier interrupted run")
        try:
            self._run_numbers(numbers, progress, results)
        finally:
            # Also when the run is interrupted (Ctrl+C, SIGTERM): no test chat may stay in the owner's list
            self.cleanup()
            self.sweep_leftovers()
        return results

    def _run_numbers(self, numbers: list[int], progress: Callable[[str], None] | None, results: list) -> None:
        for number in numbers:
            result = ScenarioResult(number, SCENARIOS[number])
            if progress:
                progress(f"[{number}] {result.name} ...")
            started = time.monotonic()
            self.log.mark()
            try:
                getattr(self, f"scenario_{number}")(result)
            except ScenarioAbort:
                result.check(False, "scenario aborted after a failed prerequisite")
            except Exception as exc:                   # noqa: BLE001 - a broken scenario is a failure, not a crash
                result.check(False, "unexpected exception", f"{type(exc).__name__}: {exc}")
            for problem in self.cleanup():
                result.note(problem)
            errors = self.log.new_errors()
            if self.log.available:
                result.check(not errors, "engine log without new ERROR lines", " | ".join(errors[:3])[:500])
            result.seconds = time.monotonic() - started
            results.append(result)
            if progress:
                progress(f"[{number}] {result.status} ({result.seconds:.0f}s)")



# --------------------------------------------------------------------------- #
# Output and command line
# --------------------------------------------------------------------------- #

def format_table(results: list[ScenarioResult]) -> str:
    rows = [("#", "Scenario", "Result", "Time", "Checks", "Details")]
    for r in results:
        detail = r.failures[0] if r.failures else (r.notes[0] if r.notes else "")
        rows.append((str(r.number), r.name, r.status, f"{r.seconds:.0f}s", str(r.checks), detail[:90]))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)]
    lines = []
    for index, row in enumerate(rows):
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row[:-1])) + "  " + row[-1])
        if index == 0:
            lines.append("-" * (sum(widths) + 2 * len(widths) + 8))
    for r in results:
        extra = r.failures + [f"note: {n}" for n in r.notes]
        if len(extra) > 1 or r.failures:
            lines.append(f"\n[{r.number}] {r.name}: {r.status}")
            lines.extend(f"  - {item}" for item in extra)
    failed = sum(1 for r in results if r.status == "FAIL")
    lines.append(f"\n{len(results) - failed}/{len(results)} scenarios without failures"
                 + (f", {failed} FAILED" if failed else ""))
    return "\n".join(lines)


def parse_scenarios(text: str | None) -> list[int]:
    if not text:
        return list(SCENARIOS)
    numbers = []
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            low, high = (int(x) for x in part.split("-", 1))
            numbers.extend(range(low, high + 1))
        elif part:
            numbers.append(int(part))
    unknown = [n for n in numbers if n not in SCENARIOS]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown scenario(s): {unknown} (1-{len(SCENARIOS)})")
    return list(dict.fromkeys(numbers))


def default_model(transport: Transport) -> str | None:
    """The engine's fast model (router.fast_model), else its default model when it is not 'auto'."""
    status, config = transport.call("GET", "/api/config")
    if status != 200 or not isinstance(config, dict):
        return None
    fast = (config.get("router") or {}).get("fast_model")
    default = config.get("default_model")
    return fast or (default if default and default != "auto" else None)


def preflight(transport: Transport, model: str | None) -> tuple[str | None, str]:
    """(model to use, problem): the engine answers and the model exists."""
    status, health = transport.call("GET", "/api/health")
    if status != 200:
        return None, f"engine not reachable or unhealthy: HTTP {status} {health}"
    model = model or default_model(transport)
    if not model:
        return None, "no model given and the engine reports no fast/default model: use --model"
    status, models = transport.call("GET", "/api/models")
    if status == 200 and isinstance(models, list) and models and model not in {m.get("name") for m in models}:
        return None, f"model {model!r} not available on the engine"
    return model, ""


def _terminate(signum, frame) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None, transport: Transport | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live end-to-end smoke test of a running CarlEgid engine.")
    parser.add_argument("--engine", default=None, help="engine URL (default: as the CLI: this computer's engine, https then http)")
    parser.add_argument("--model", default=None, help="model of the turns (default: the engine's fast model)")
    parser.add_argument("--effort", default="fast", choices=["fast", "normal", "deep", "heavy"])
    parser.add_argument("--scenario", default=None, help="scenarios to run: 3 | 1,4 | 2-5 (default: all)")
    parser.add_argument("--json", action="store_true", help="machine-readable output on stdout")
    parser.add_argument("--keep", action="store_true", help="keep the test chats instead of deleting them")
    parser.add_argument("--log", default=None, help="engine log to watch (default: <data_dir>/logs/engine.log)")
    parser.add_argument("--turn-timeout", type=float, default=900.0, help="seconds allowed for one turn")
    parser.add_argument("--list", action="store_true", help="list the scenarios and exit")
    args = parser.parse_args(argv)
    if args.list:
        for number, name in SCENARIOS.items():
            print(f"{number}  {name}")
        return 0
    try:
        numbers = parse_scenarios(args.scenario)
    except (argparse.ArgumentTypeError, ValueError) as exc:
        parser.error(str(exc))
    engine = args.engine or ("in-process" if transport is not None else default_engine_url())   # given: no probe
    transport = transport or HttpTransport(engine, token=default_token(), turn_timeout=args.turn_timeout)
    model, problem = preflight(transport, args.model)
    if problem:
        if args.json:
            print(json.dumps({"engine": engine, "ok": False, "error": problem, "results": []}, indent=2))
        else:
            print(f"smoke_live: {problem}", file=sys.stderr)
        return 2
    log = LogWatch(Path(args.log) if args.log else engine_log_path())
    options = SmokeOptions(model=model, effort=args.effort, keep=args.keep, turn_timeout=args.turn_timeout)
    progress = None if args.json else (lambda line: print(line, flush=True))
    if progress:
        progress(f"CarlEgid smoke test: engine {engine}, model {model}, effort {args.effort}, "
                 f"log {log.path if log.available else 'not found (log check off)'}")
    signal.signal(signal.SIGTERM, _terminate)          # a killed run still deletes its chats (finally in run)
    results = Smoke(transport, options, log, ChatLedger(SMOKE_LEDGER)).run(numbers, progress)
    ok = not any(r.status == "FAIL" for r in results)
    if args.json:
        print(json.dumps({"engine": engine, "model": model, "effort": args.effort, "ok": ok,
                          "log_checked": log.available, "results": [r.to_dict() for r in results]}, indent=2))
    else:
        print()
        print(format_table(results))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
