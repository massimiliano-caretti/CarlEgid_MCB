"""
One chat turn in the terminal: sends the message, shows the streamed events and answers the
permission requests.

    stdout  the answer (Markdown rendered on a terminal, unchanged when piped), or with --json
            every raw event as one JSON line
    stderr  compact tool activity ("$ cmd", "reading file…"), status lines, errors; on a terminal also a
            single live activity line ("✻ Thinking… (34 s · ↓ 1.2k tokens · 9.8k/16k)") redrawn in place
            with a carriage return and cleared before anything else is printed (never when piped)

Permission requests: on an interactive terminal the user answers y/n/a (allow once / deny /
always for this chat); otherwise they are denied, unless --yes approves them automatically.

The end of a turn is its "done" event (a recipe's: "recipe_result"). A stream that ends before it (the connection
dropped) is never a success: the CLI follows the turn again (GET /api/chat/{id}/stream, as the web page reconnects:
what was shown already is not shown twice), reads the answer the engine saved when the turn ended meanwhile, and
otherwise says so and exits with an error.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass, field
from typing import Any, Callable, TextIO

from carlegid_cli.client import PROJECT_DIR, BackgroundStream, EngineClient, EngineError, SigintLatch
from carlegid_cli.render import BOLD, DIM, RED, RESET, YELLOW, MarkdownStream, terminal_safe
from carlegid_cli.turn_follow import INCOMPLETE, MAX_REATTACH, REATTACH_MARKERS, Replay, saved_answer

EXIT_OK, EXIT_ERROR, EXIT_DENIED = 0, 1, 2

Prompter = Callable[[str], "str | None"]


@dataclass
class TurnOptions:
    color_out: bool = False           # render Markdown on stdout
    color_err: bool = False           # colors on stderr
    json_mode: bool = False
    auto_yes: bool = False
    prompter: Prompter | None = None  # None = non-interactive (permissions denied unless auto_yes)
    language: str | None = None       # translate the engine's localizable texts (status, summaries)


@dataclass
class TurnResult:
    """What the terminal needs of a turn. A script that measures a turn (files changed, diff, tests run,
    resources) uses the SDK's TurnResult instead (integrations/python-client/carlegid_sdk/turn_result.py)."""
    conversation_id: str | None = None
    text: str = ""
    error: str | None = None
    denied: bool = False
    interrupted: bool = False
    events: list[dict] = field(default_factory=list)
    stats: dict | None = None         # final statistics of the turn (last "activity" event, phase "done")
    final: str = ""                   # the last saved answer (message_end): a turn of several steps saves one
                                      # message per step, and `text` holds the tokens of them all

    @property
    def exit_code(self) -> int:
        if self.denied:
            return EXIT_DENIED
        if self.error or self.interrupted:
            return EXIT_ERROR
        return EXIT_OK


# --------------------------------------------------------------------------- #
# Localization of the engine texts (optional: English by default)
# --------------------------------------------------------------------------- #

_catalogs: dict[str, dict[str, str]] = {}


def localized(event: dict, field_name: str, language: str | None) -> str:
    """The English text of the event, or its translation when a catalog of `language` exists."""
    text = str(event.get(field_name) or "")
    if not language or language == "en":
        return text
    prefix = field_name[:-4] if field_name.endswith("text") else f"{field_name}_"
    key, params = event.get(f"{prefix}key"), event.get(f"{prefix}params") or {}
    if not key:
        return text
    if language not in _catalogs:
        try:
            catalog = json.loads((PROJECT_DIR / "interface" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            catalog = {}
        _catalogs[language] = catalog if isinstance(catalog, dict) else {}
    template = _catalogs[language].get(key) if isinstance(key, str) else None
    if not isinstance(template, str) or not template:
        return text
    try:
        return template.format(**params) if isinstance(params, dict) else text
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return text


# --------------------------------------------------------------------------- #
# Compact description of the tool calls
# --------------------------------------------------------------------------- #

def _short(value: Any, limit: int = 120) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def describe_tool_call(name: str, arguments: dict | None) -> str:
    args = arguments if isinstance(arguments, dict) else {}
    path = args.get("path") or args.get("file_path") or args.get("file") or ""
    if name in {"run_shell", "shell_session"}:
        command = args.get("command") or args.get("input") or args.get("action") or ""
        return f"$ {_short(command, 200)}"
    if name in {"read_file", "inspect_file", "file_outline"}:
        return f"reading {_short(path)}…"
    if name == "write_file":
        return f"writing {_short(path)}…"
    if name in {"edit_file", "multi_edit"}:
        return f"editing {_short(path)}…"
    if name == "list_directory":
        return f"listing {_short(path or '.')}…"
    if name in {"search_code", "find_files"}:
        return f"searching {_short(args.get('pattern') or args.get('query') or args.get('glob') or '')}…"
    if name == "web_search":
        return f"searching the web: {_short(args.get('query', ''))}…"
    if name in {"fetch_webpage", "view_webpage", "download_file"}:
        return f"fetching {_short(args.get('url', ''))}…"
    if name in {"run_python", "python_session"}:
        first_line = next((line for line in str(args.get("code", "")).splitlines() if line.strip()), "")
        return f"python: {_short(first_line, 100)}" if first_line else "running Python…"
    if name == "run_tests":
        return f"running tests{(' ' + _short(args.get('target') or args.get('path'))) if args.get('target') or args.get('path') else ''}…"
    if name.startswith("git_"):
        return f"git {name[4:]}"
    if name == "open_project":
        return f"opening project {_short(path or args.get('folder', ''))}…"
    detail = next((args[key] for key in ("query", "path", "url", "name", "prompt", "task") if args.get(key)), "")
    return f"⚙ {name}" + (f" {_short(detail, 80)}" if detail else "")


# --------------------------------------------------------------------------- #
# Live activity line ("activity" events of the engine, engine/agents/runs/activity/)
# --------------------------------------------------------------------------- #

SPINNER = "·✢✳✶✻✽✻✶✳✢"
CLEAR_LINE = "\r\x1b[2K"
PHASE_TEXTS = {
    "queued": "Queued…", "loading_model": "Loading the model…", "reading_prompt": "Reading the prompt…",
    "thinking": "Thinking…", "writing": "Writing…", "working": "Working…",
    "waiting_permission": "Waiting for your permission…", "waiting_gpu": "Waiting for the GPU…",
    "compacting": "Compacting the context…", "verifying": "Verifying…", "reviewing": "Reviewing the result…",
}


def format_tokens(value: Any) -> str:
    """830 -> "830", 1234 -> "1.2k", 16384 -> "16k", 2500000 -> "2.5M"."""
    try:
        n = max(0, round(float(value)))
    except (TypeError, ValueError):
        n = 0
    if n < 1000:
        return str(n)
    if n < 10000:
        return f"{n / 1000:.1f}".removesuffix(".0") + "k"
    if n < 999500:
        return f"{round(n / 1000)}k"
    return f"{n / 1_000_000:.1f}".removesuffix(".0") + "M"


def format_duration(seconds: Any) -> str:
    """7.4 -> "7 s", 125 -> "2 min 05 s", 3720 -> "1 h 02 min"."""
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        total = 0
    if total < 60:
        return f"{total} s"
    hours, minutes = divmod(total // 60, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min {total % 60:02d} s"


def activity_text(event: dict) -> str:
    """One line describing an activity event (without the spinner)."""
    phase = str(event.get("phase") or "working")
    if phase.startswith("tool:"):
        text = f"Running {event.get('tool') or phase[5:]}…"
    elif phase in ("verifying", "reviewing") and (event.get("detail") or event.get("progress")):
        progress = event.get("progress") or {}
        count = f"{progress.get('done')}/{progress.get('total')}" if progress.get("total") else ""
        detail = " ".join(part for part in (str(event.get("detail") or ""), count) if part)
        text = f"{'Verifying' if phase == 'verifying' else 'Reviewing'}: {detail}…"
    else:
        text = PHASE_TEXTS.get(phase, PHASE_TEXTS["working"])
    parts = [format_duration(event.get("elapsed_s"))]
    if event.get("output_tokens"):
        parts.append(f"↓ {format_tokens(event['output_tokens'])} tokens")
    used, window = event.get("context_used") or event.get("prompt_tokens"), event.get("num_ctx")
    if used and window:
        shown = f"{used / 1000:.1f}".removesuffix(".0") + "k" if 1000 <= used < 100000 else format_tokens(used)
        parts.append(f"{shown}/{format_tokens(window)}")
    label = f" {event['label']}" if phase.startswith("tool:") and event.get("label") else ""
    return f"{text} ({' · '.join(parts)}){label}"


def turn_summary(stats: dict | None) -> str:
    """Footer of the answer: "34 s · 2.1k tokens · 12 t/s"."""
    if not stats:
        return ""
    parts = [format_duration(stats.get("elapsed_s"))]
    if stats.get("output_tokens"):
        parts.append(f"{format_tokens(stats['output_tokens'])} tokens")
    rate = stats.get("tokens_per_s")
    if rate:
        parts.append(f"{round(rate) if rate >= 10 else round(rate, 1)} t/s")
    return " · ".join(parts)


class StatusLine:
    """A single line on a terminal's stderr, redrawn in place; cleared before anything else is written."""

    def __init__(self, err: TextIO, enabled: bool, color: bool):
        self.err = err
        self.enabled = enabled
        self.color = color
        self.shown = False
        self.frame = 0
        self.last = ""

    def show(self, text: str) -> None:
        if not self.enabled:
            return
        self.last = text
        self.frame = (self.frame + 1) % len(SPINNER)
        width = max(20, shutil.get_terminal_size((80, 24)).columns - 1)
        line = f"{SPINNER[self.frame]} {terminal_safe(text)}"
        line = line if len(line) <= width else line[:width - 1] + "…"
        self.err.write(CLEAR_LINE + (f"{DIM}{line}{RESET}" if self.color else line))
        self.err.flush()
        self.shown = True

    def clear(self) -> None:
        if self.shown:
            self.err.write(CLEAR_LINE)
            self.err.flush()
            self.shown = False


def _is_tty(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# Turn
# --------------------------------------------------------------------------- #

class TurnPrinter:
    """Turns the engine events into terminal output."""

    def __init__(self, client: EngineClient, options: TurnOptions, out: TextIO, err: TextIO, result: TurnResult):
        self.client = client
        self.options = options
        self.out = out
        self.err = err
        self.result = result
        self.shared_terminal = _is_tty(out)
        self.markdown = MarkdownStream(out, options.color_out, sanitize=self.shared_terminal and not options.json_mode)
        self.thinking_shown = False
        self.warned_auto_yes = False
        # Live activity line: only on a terminal stderr, never with --json; when stdout is the same terminal
        # it is drawn only while the answer is not in the middle of a line
        self.err_terminal = _is_tty(err)
        self.status = StatusLine(err, self.err_terminal and not options.json_mode, options.color_err)
        self.activity: dict | None = None
        self.saw_activity = False                    # an engine without activity events keeps the old notes
        self.end_types = ("done",)                   # the event that ends the turn (a recipe: "recipe_result")
        self.ended = False
        self.turn_seq: int | None = None             # seq of the person's message of this turn ("history")
        self.replay: Replay | None = None            # a reattached stream repeating the turn so far
        self.resumed = False                         # its "resume" marker arrived

    # -- helpers ------------------------------------------------------------

    def _style(self, text: str, style: str) -> str:
        return f"{style}{text}{RESET}" if self.options.color_err else text

    def note(self, text: str, style: str = DIM) -> None:
        """One line on stderr; on a shared terminal it never starts in the middle of the answer."""
        if self.err_terminal or self.options.color_err:
            text = terminal_safe(text)               # tool arguments and engine texts carry no escape codes here
        self.status.clear()
        if self.markdown.wrote_anything and not self.markdown.ends_with_newline and self.options.color_out:
            self.markdown.out.write("\n")
            self.markdown.ends_with_newline = True
        self.err.write(self._style(text, style) + "\n")
        self.err.flush()
        self.redraw_status()

    def redraw_status(self) -> None:
        """Draws the activity line again (not while the answer is being written on the same terminal)."""
        activity = self.activity
        if not self.status.enabled or not activity or activity.get("phase") == "done":
            return
        if self.shared_terminal and (activity.get("phase") == "writing"
                                     or (self.markdown.wrote_anything and not self.markdown.ends_with_newline)):
            return
        self.status.show(activity_text(activity))

    def on_activity(self, event: dict) -> None:
        self.saw_activity = True
        if event.get("phase") == "done":
            self.activity = None
            self.status.clear()
            self.result.stats = event.get("turn") or None
            return
        self.activity = event
        if self.shared_terminal and event.get("phase") == "writing":
            self.status.clear()
        self.redraw_status()

    def _t(self, event: dict, field_name: str) -> str:
        return localized(event, field_name, self.options.language)

    # -- events -------------------------------------------------------------

    def follow_again(self) -> None:
        """The stream is opened again: what was shown so far is skipped when the engine repeats it."""
        self.replay, self.resumed = Replay(self.result.events), False

    def handle(self, event: dict) -> None:
        kind = event.get("type")
        if kind in REATTACH_MARKERS:
            self.resumed = True                      # a reattachment's markers: the replay follows
            return
        if self.replay is not None:
            if kind in self.end_types and not self.resumed:
                return                               # ended before the stream opened again: its saved answer is read
            admitted = self.replay.admit(event)
            if self.replay.over:
                self.replay = None
            if admitted is None:
                return
            event = admitted
        if kind in self.end_types:
            self.ended = True
        if kind == "history":
            seqs = [m.get("seq") for m in event.get("messages") or [] if isinstance(m, dict)]
            self.turn_seq = max((seq for seq in seqs if isinstance(seq, int)), default=self.turn_seq)
        self.result.events.append(event)
        if kind == "conversation" and isinstance(event.get("conversation"), dict):
            self.result.conversation_id = event["conversation"].get("id") or self.result.conversation_id
        if kind == "permission_request":
            self.permission(event)
            return
        if kind == "error":
            self.result.error = self._t(event, "text") or "unknown error"
        if kind == "permission_resolved" and event.get("decision") == "deny":
            self.result.denied = True
        if self.options.json_mode:
            self.out.write(json.dumps(event, ensure_ascii=False) + "\n")
            self.out.flush()
            return
        if kind == "activity":
            self.on_activity(event)
            return
        if kind == "token":
            if self.shared_terminal:
                self.status.clear()                  # the answer never mixes with the activity line
            self.thinking_shown = False
            self.result.text += event.get("text", "")
            self.markdown.feed(event.get("text", ""))
        elif kind == "thinking":
            if not self.thinking_shown and self.options.color_err and not self.saw_activity:
                self.note("thinking…")
            self.thinking_shown = True
        elif kind == "tool_call":
            label = f"[{event['agent']}] " if event.get("agent") else ""
            self.note(label + describe_tool_call(str(event.get("name", "")), event.get("arguments")))
        elif kind == "tool_result" and not event.get("ok", True):
            first = next((line for line in str(event.get("output", "")).splitlines() if line.strip()), "")
            self.note(f"✖ {event.get('name', '')}: {_short(first, 200)}", YELLOW)
        elif kind == "status":
            self.note(f"· {self._t(event, 'text')}")
        elif kind == "attachment":
            info = event.get("file") or {}
            if info.get("kind") == "choices":
                self.note("options: " + " | ".join(str(option) for option in info.get("options", [])), BOLD)
            else:
                where = info.get("path") or info.get("url") or info.get("id") or ""
                self.note(f"attachment: {info.get('name', '')} {where}".rstrip())
        elif kind == "user_interjection":
            self.note("· message taken in")
        elif kind == "error":
            self.note(f"error: {self.result.error}", RED)
        elif kind == "message_end":
            message = event.get("message") or {}
            if message.get("content"):
                self.result.final = str(message["content"])
            if not self.result.text and message.get("content"):
                # Answer delivered only at the end (e.g. a question of the agent): show it anyway
                self.result.text = str(message["content"])
                self.markdown.feed(self.result.text)

    def permission(self, event: dict) -> None:
        request_id = str(event.get("request_id", ""))
        summary = self._t(event, "summary") or str(event.get("tool", ""))
        warning = self._t(event, "warning")
        if self.options.json_mode:
            self.out.write(json.dumps(event, ensure_ascii=False) + "\n")
            self.out.flush()
        destructive = event.get("destructive")
        if destructive:
            decision = self.destructive_decision(destructive, summary, warning)
        elif self.options.auto_yes:
            decision = "allow_once"
            self.note(f"auto-approved (--yes): {summary}", YELLOW)
        elif self.options.prompter is not None:
            self.note(f"CarlEgid asks for permission: {summary}", BOLD)
            if warning:
                self.note(f"  warning: {warning}", YELLOW)
            decision = self.ask_decision()
        else:
            decision = "deny"
            self.note(f"permission denied (non-interactive): {summary}  [use --yes to approve]", YELLOW)
        if decision == "deny":
            self.result.denied = True
        try:
            self.client.resolve_permission(request_id, decision)
        except EngineError as exc:
            self.note(f"could not send the decision: {exc.detail}", RED)

    def destructive_decision(self, destructive: dict, summary: str, warning: str) -> str:
        """Destructive action: never approved by --yes; with a terminal only the word 'yes' confirms it."""
        for item in destructive.get("items") or []:
            title = {"title": item.get("title"), "title_key": item.get("key"), "title_params": item.get("params")}
            self.note(f"  ! {localized(title, 'title', self.options.language)}", RED)
            for line in (item.get("lines") or [])[:12]:
                self.note(f"      {line}")
        if warning:
            self.note(f"  {warning}", YELLOW)
        if self.options.prompter is None or self.options.auto_yes:
            self.note(f"destructive action refused (needs an explicit confirmation in a terminal or in CarlEgid): {summary}",
                      YELLOW)
            return "deny"
        answer = self.options.prompter("  DESTRUCTIVE action: type 'yes' to run it, anything else cancels: ")
        return "confirm_destructive" if (answer or "").strip().lower() == "yes" else "deny"

    def ask_decision(self) -> str:
        assert self.options.prompter is not None
        while True:
            answer = self.options.prompter("  allow? [y]es / [n]o / [a]lways in this chat: ")
            if answer is None:
                return "deny"
            answer = answer.strip().lower()
            if answer in {"y", "yes"}:
                return "allow_once"
            if answer in {"a", "always"}:
                return "allow_always"
            if answer in {"n", "no", ""}:
                return "deny"


def run_turn(client: EngineClient, body: dict, options: TurnOptions,
             out: TextIO | None = None, err: TextIO | None = None, path: str = "/api/chat") -> TurnResult:
    """
    Sends one message (POST /api/chat) and prints the answer. Ctrl+C stops the turn on the engine.
    path="/api/recipes/run": a recipe run (its turns, checks and retries arrive as one stream of the same events).
    """
    out, err = out or sys.stdout, err or sys.stderr
    result = TurnResult(conversation_id=body.get("conversation_id"))
    printer = TurnPrinter(client, options, out, err, result)
    chat = path == "/api/chat"
    if not chat:
        printer.end_types = ("recipe_result",)
    stream = BackgroundStream(client.stream_chat(body) if chat else client.stream_chat(body, path))
    stopping = stop_sent = False
    attempts = 0

    def send_stop() -> bool:
        """The stop request, once the chat id is known (a new chat or a recipe learns it from the stream)."""
        if not result.conversation_id:
            return False
        try:
            client.stop(result.conversation_id)
        except EngineError as exc:
            printer.note(f"could not stop the turn: {exc.detail}", RED)
        return True

    def interrupt() -> bool:
        """One Ctrl+C: the first stops the turn on the engine, the second stops waiting (True = leave)."""
        nonlocal stopping, stop_sent
        result.interrupted = True
        if stopping:
            printer.note("interrupted", YELLOW)
            return True
        stopping = True
        printer.note("interrupting… (Ctrl+C again to stop waiting)", YELLOW)
        stop_sent = send_stop()
        return False

    def follow_again() -> BackgroundStream | None:
        """The stream ended before the end of the turn: the turn's stream again while it runs (None = no more)."""
        nonlocal attempts
        if printer.ended or result.interrupted or not chat or not result.conversation_id or attempts >= MAX_REATTACH:
            return None
        attempts += 1
        try:
            running = client.busy(result.conversation_id)
        except EngineError:
            return None
        if not running:
            saved_answer(client, printer)            # ended meanwhile: the answer the engine saved, if any
            return None
        printer.note("· the connection to the engine dropped: following the turn again…", YELLOW)
        printer.follow_again()
        return BackgroundStream(client.resume_stream(result.conversation_id))

    with SigintLatch() as latch:          # Ctrl+C is counted while waiting, never raised mid-queue
        while True:
            try:
                if any(interrupt() for _ in range(latch.take())):
                    break
                try:
                    event = stream.next()
                except StopIteration:
                    again = follow_again()
                    if again is None:
                        break
                    stream = again
                    continue
                if event is not None:
                    with latch.raising():          # printing and permission prompts stay interruptible
                        printer.handle(event)
                    if stopping and not stop_sent:
                        stop_sent = send_stop()          # Ctrl+C came before the engine named the chat
            except KeyboardInterrupt:
                if interrupt():
                    break
    printer.status.clear()
    if not options.json_mode:
        printer.markdown.finish()
        if printer.status.enabled and result.stats and not result.interrupted:
            printer.note(turn_summary(result.stats))          # "34 s · 2.1k tokens · 12 t/s"
    if not printer.ended and not result.interrupted:
        # never a silent success: a turn whose end never arrived is an error (exit code 1)
        detail = stream.failure.detail if stream.failure else INCOMPLETE
        if result.conversation_id:
            detail += f" (chat {result.conversation_id}: the answer may still arrive there)"
        result.error = result.error or detail
        printer.note(f"error: {detail}", RED)
    return result


def tty_prompter(device: str = "/dev/tty") -> Prompter | None:
    """
    Reads the answers from the controlling terminal (works even when stdin is a pipe). The terminal is opened twice,
    once to read and once to write: a terminal cannot seek, so Python refuses to open it "r+" in text mode
    (io.UnsupportedOperation, an OSError), and every question was silently treated as "no terminal" (2026-12-01).
    """
    try:
        reader = open(device, encoding="utf-8")                # noqa: SIM115 - kept open for the whole run
    except OSError:
        return None
    try:
        writer = open(device, "w", encoding="utf-8")           # noqa: SIM115 - kept open for the whole run
    except OSError:
        reader.close()
        return None

    def prompt(question: str) -> str | None:
        try:
            writer.write(question)
            writer.flush()
            line = reader.readline()
            return line if line else None
        except KeyboardInterrupt:
            try:
                writer.write("\n")
                writer.flush()
            except OSError:
                pass
            return None
        except OSError:
            return None

    return prompt

