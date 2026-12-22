"""
Command line of the `carlegid` command: argument parsing, the ask/run commands and the chat REPL; `doctor` (health
checks, carlegid_cli/doctor.py), `monitor` (the live monitor, carlegid_cli/monitor.py), `acp` (Agent Client Protocol
server, carlegid_cli/acp.py), `mcp-serve` (MCP server of a subset of CarlEgid's tools, carlegid_cli/mcp_serve.py),
`review` (the review panel, carlegid_cli/review.py), `start` / `stop` / `open` / `status` (the engine folder's
launchers, carlegid_cli/launch.py); `connect`, `batch`, `replay` (redo and compare: replay.py), `desktop` (desktop.py).

ask / run options for scripts:
  --image FILE          attached to the message (uploaded to the chat first; repeatable)
  --output-schema FILE  the final answer printed as JSON that follows the JSON schema in FILE (and nothing else on
                        stdout): after the turn the engine converts the answer with one model call, the schema passed
                        to Ollama as `format`, the reply repaired and validated (engine/agents/chat/structured_output.py);
                        an answer that does not validate exits with 1 and the errors on stderr.
Headless options of ask / run / chat (--allowed-tools, --disallowed-tools, --permission-mode, --system-prompt,
--append-system-prompt, --max-turns, --cwd, --resume, --output-format): carlegid_cli/headless.py.

Exit codes: 0 answer completed, 1 error (engine not reachable, error during the turn, interrupted, an answer that
does not follow --output-schema), 2 at least one permission request was denied, or a usage error before anything
ran (argparse: unknown option, wrong value); a rule of --disallowed-tools refuses without asking (the call fails,
the turn goes on: still 0); `review`: 3 confirmed high findings; `replay`: 3 worse or a regression.
"""

from __future__ import annotations

import argparse
import atexit
import io
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, TextIO

from carlegid_cli.arguments import EFFORTS, build_parser  # noqa: F401  (build_parser: importable from app, as before)
from carlegid_cli.client import EngineClient, EngineError, default_engine_url, default_token, load_cli_config, save_cli_config
from carlegid_cli import batch, connect, connectors, delivery, desktop, headless, monitor, project, replay, session_commands, training
from carlegid_cli.inputs import check_run, compose_prompt, load_output_schema, recipe_params, stdin_context  # noqa: F401
from carlegid_cli.launch import COMMANDS as LAUNCH_COMMANDS, cmd_launch
from carlegid_cli.render import BOLD, DIM, RESET, YELLOW
from carlegid_cli.turn import EXIT_ERROR, EXIT_OK, Prompter, TurnOptions, _is_tty, run_turn, tty_prompter

PLAN_FIELDS = ("plan_mode", "plan")
HISTORY_FILE = Path(os.environ.get("CARLEGID_HISTORY") or Path.home() / ".carlegid_history")
_UNSET: Any = object()


# --------------------------------------------------------------------------- #
# Session: conversation and options shared by the commands
# --------------------------------------------------------------------------- #

class Session:
    def __init__(self, client: EngineClient, args: argparse.Namespace, out: TextIO, err: TextIO,
                 prompter: Prompter | None):
        self.client = client
        self.out = out
        self.err = err
        self.model: str | None = args.model
        self.effort: str = args.effort
        self.language, self.agent = args.lang, getattr(args, "agent", None)   # agent: a custom agent of CarlEgid
        self.conversation_id: str | None = None
        self.project_id: str | None = None
        self.project_name: str | None = None
        self.code_folder: str | None = None
        self.plan_field: str | None = None
        self.plan_mode = False
        self.images: list[Path] = [Path(p).expanduser() for p in getattr(args, "image", None) or []]
        self.output_schema: dict | None = None          # --output-schema (read by cmd_ask / cmd_run)
        self.headless = headless.from_args(args)         # rules, permission mode, instructions, steps, output format
        machine = args.json or self.headless.output_format != "text"     # stdout is for a program
        self.color_err = _is_tty(err) and not os.environ.get("NO_COLOR")
        self.options = TurnOptions(
            color_out=_is_tty(out) and not os.environ.get("NO_COLOR") and not machine,
            color_err=self.color_err,
            json_mode=args.json or self.headless.output_format == "stream-json",
            auto_yes=args.yes,
            prompter=None if (machine or args.yes) else prompter,
            language=args.lang,
        )
        if args.chat or getattr(args, "resume", None):
            self.conversation_id = args.chat or args.resume
        elif getattr(args, "continue_last", False) and not args.new:
            self.conversation_id = load_cli_config().get("last_conversation")

    # -- output -------------------------------------------------------------

    def info(self, text: str, style: str = DIM) -> None:
        self.err.write((f"{style}{text}{RESET}" if self.color_err else text) + "\n")
        self.err.flush()

    def error(self, text: str) -> None:
        self.info(f"error: {text}", "\033[31m")

    # -- conversation -------------------------------------------------------

    def ensure_conversation(self) -> str:
        if not self.conversation_id:
            conversation = self.client.create_conversation(model=self.model, project_id=self.project_id)
            self.conversation_id = conversation["id"]
            if self.code_folder:
                self.client.set_code_folder(self.conversation_id, self.code_folder)
        return self.conversation_id

    def open_project(self, target: str) -> None:
        """A folder of this computer (code project of the chat) or the name of a CarlEgid project."""
        folder = Path(target).expanduser()
        if folder.is_dir():
            self.code_folder = str(folder.resolve())
            if self.conversation_id:
                self.client.set_code_folder(self.conversation_id, self.code_folder)
            self.info(f"code project: {self.code_folder}")
            return
        projects = self.client.list_projects()
        wanted = target.strip().lower()
        match = (next((p for p in projects if str(p.get("name", "")).lower() == wanted), None)
                 or next((p for p in projects if str(p.get("name", "")).lower().startswith(wanted)), None)
                 or next((p for p in projects if p.get("id") == target), None))
        if not match:
            raise EngineError(404, f"'{target}' is neither a folder nor a CarlEgid project")
        self.project_id, self.project_name = match["id"], match.get("name") or match["id"]
        self.conversation_id = None                  # project chats are new chats inside the project
        self.info(f"project: {self.project_name} (the next message starts a new chat in it)")

    def remember(self) -> None:
        if self.conversation_id:
            config = load_cli_config()
            config["last_conversation"] = self.conversation_id
            save_cli_config(config)

    def body(self, message: str, resume: bool = False) -> dict:
        body: dict[str, Any] = {
            "conversation_id": self.conversation_id, "message": message, "model": self.model,
            "effort": self.effort, "computer_access": True,
        }
        body.update({key: value for key, value in (("language", self.language), ("agent", self.agent)) if value})
        if self.plan_field and self.plan_mode:
            body[self.plan_field] = True
        if resume:
            body["resume"] = True          # continue an interrupted turn with its own options
        body.update(self.headless.fields())             # the headless flags (nothing at their defaults)
        return body

    def send(self, message: str, resume: bool = False) -> int:
        try:
            self.ensure_conversation()
            attachments = [self.client.upload_file(self.conversation_id, image)["id"] for image in self.images]
        except EngineError as exc:
            self.error(exc.detail)
            return EXIT_ERROR
        except (OSError, KeyError, TypeError) as exc:
            self.error(f"image not attached: {exc}")
            return EXIT_ERROR
        self.images = []                              # attached once (the REPL never has them)
        body = self.body(message, resume)
        if attachments:
            body["attachment_ids"] = attachments
        structured = self.output_schema is not None
        one_object = self.headless.output_format == "json" and not self.options.json_mode
        # With a schema stdout carries only the JSON: the streamed answer is not printed (the events still are
        # with --json, followed by one "structured_output" line); --output-format json: one result object only
        out = self.out if (self.options.json_mode or not (structured or one_object)) else io.StringIO()
        result = run_turn(self.client, body, self.options, out, self.err)
        self.conversation_id = result.conversation_id or self.conversation_id
        self.remember()
        code = result.exit_code if not structured or result.exit_code != EXIT_OK else self.print_structured()
        if one_object and not structured:
            self.out.write(headless.json_result(result, code, self.conversation_id) + "\n")
            self.out.flush()
        return code

    def print_structured(self) -> int:
        """The final answer as JSON following --output-schema on stdout (EXIT_ERROR when it does not validate)."""
        try:
            outcome = self.client.structured_output(self.conversation_id, self.output_schema or {})
        except EngineError as exc:
            self.error(exc.detail)
            return EXIT_ERROR
        if self.options.json_mode:
            self.out.write(json.dumps({"type": "structured_output", **outcome}, ensure_ascii=False) + "\n")
        elif outcome.get("ok"):
            self.out.write(json.dumps(outcome.get("data"), ensure_ascii=False, indent=2) + "\n")
        self.out.flush()
        if not outcome.get("ok"):
            self.error("the answer does not follow the output schema: " + "; ".join(outcome.get("errors") or []))
            return EXIT_ERROR
        return EXIT_OK


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def _start(session: Session, args: argparse.Namespace) -> bool:
    for image in session.images:
        if not image.is_file():
            session.error(f"--image: file not found: {image}")
            return False
    if getattr(args, "output_schema", None):
        try:
            session.output_schema = load_output_schema(args.output_schema)
        except ValueError as exc:
            session.error(str(exc))
            return False
    if args.yes:
        session.info("warning: --yes approves every permission request automatically "
                     "(commands, file changes, messages)", YELLOW)
    if args.project:
        try:
            session.open_project(args.project)
        except EngineError as exc:
            session.error(exc.detail)
            return False
    return session_commands.prepare(session, args)          # --fork-session, --worktree


def _one_turn(session: Session, args: argparse.Namespace, message: str) -> int:
    if not _start(session, args):
        return EXIT_ERROR
    code = session.send(message)
    session_commands.finish(session, args)                 # --worktree: its branch and how to merge it
    return code


def cmd_ask(session: Session, args: argparse.Namespace, stdin: TextIO) -> int:
    message = compose_prompt(args.prompt, stdin)
    if not message and not session.images:
        session.error("empty question (usage: carlegid ask \"question\")")
        return EXIT_ERROR
    return _one_turn(session, args, message)


def cmd_recipe(session: Session, args: argparse.Namespace) -> int:
    """carlegid run --recipe FILE [--params k=v ...] [--project PATH]: the recipe run streamed by the engine."""
    try:
        text = Path(args.recipe).expanduser().read_text(encoding="utf-8")
        params = recipe_params(args.params)
    except (OSError, ValueError) as exc:
        session.error(str(exc))
        return EXIT_ERROR
    body: dict[str, Any] = {"recipe": text, "params": params, "model": session.model, "language": session.language}
    if args.project:
        folder = Path(args.project).expanduser()
        if not folder.is_dir():
            session.error(f"--project with a recipe must be a folder of this computer: {args.project}")
            return EXIT_ERROR
        body["project_folder"] = str(folder.resolve())
    if session.conversation_id:
        body["conversation_id"] = session.conversation_id
    if args.yes:
        session.info("warning: --yes approves every permission request automatically "
                     "(commands, file changes, messages)", YELLOW)
    result = run_turn(session.client, body, session.options, session.out, session.err, path="/api/recipes/run")
    session.conversation_id = result.conversation_id or session.conversation_id
    session.remember()
    return result.exit_code


def cmd_run(session: Session, args: argparse.Namespace, stdin: TextIO) -> int:
    if getattr(args, "model_form", False):                # carlegid run MODEL [question]
        from carlegid_cli.model_run import cmd_run_model
        return cmd_run_model(session, args, stdin)
    if getattr(args, "recipe", None):
        return cmd_recipe(session, args)
    message = compose_prompt(args.prompt, stdin)
    if not message and not session.images:
        session.error("empty task (usage: carlegid run --project PATH \"task\")")
        return EXIT_ERROR
    return _one_turn(session, args, message)


class Repl:
    def __init__(self, session: Session, input_fn: Callable[[str], str] = input):
        self.session = session
        self.input = input_fn
        self.last_list: list[dict] = []
        self.commands = session_commands.SessionCommands(session, input_fn)   # session_commands.py

    # -- input --------------------------------------------------------------

    def prompt(self) -> str:
        label = self.session.project_name or (Path(self.session.code_folder).name if self.session.code_folder else "")
        return f"carlegid{f' [{label}]' if label else ''}> "

    def read_message(self) -> str:
        """One message: continuation lines with a trailing backslash, ``` blocks; raises EOFError on Ctrl+D."""
        line = self.input(self.prompt())
        if line.strip().startswith("```"):
            lines = [line]
            while True:
                line = self.input("... ")
                lines.append(line)
                if line.strip() == "```":
                    break
            return "\n".join(lines)
        lines = []
        while line.endswith("\\"):
            lines.append(line[:-1])
            line = self.input("... ")
        lines.append(line)
        return "\n".join(lines)

    # -- loop ---------------------------------------------------------------

    def run(self) -> int:
        session = self.session
        session.info(f"CarlEgid chat ({session.client.base_url}). /help for the commands, Ctrl+D to exit.")
        if session.conversation_id:
            self.show_conversation(session.conversation_id)
        last_code = EXIT_OK
        while True:
            try:
                text = self.read_message()
            except KeyboardInterrupt:
                session.out.write("\n")
                continue
            except EOFError:
                session.out.write("\n")
                return last_code
            text = text.strip()
            if not text:
                continue
            if text.startswith("/"):
                if self.command(text) is False:
                    return last_code
                continue
            try:
                last_code = session.send(text)
            except KeyboardInterrupt:
                session.info("interrupted")

    def command(self, line: str) -> bool | None:
        """Runs a slash command; False = exit."""
        name, _, argument = line[1:].partition(" ")
        name, argument = name.lower(), argument.strip()
        session = self.session
        try:
            if name in {"quit", "exit", "q"}:
                return False
            if name == "help":
                plan = "  /plan                  plan mode on/off (the agent plans before acting)\n" if self.plan_available() else ""
                session.info(session_commands.HELP.format(plan=plan), "")
            elif name == "new":
                session.conversation_id = None
                session.info("new chat")
            elif name == "list":
                self.list_chats()
            elif name == "continue":
                self.resume()
            elif name == "dismiss":
                self.dismiss()
            elif name == "switch":
                self.switch(argument)
            elif name == "project":
                if argument.lower() in {"off", "none", "close"}:
                    if session.conversation_id and session.code_folder:
                        session.client.set_code_folder(session.conversation_id, "")
                    session.code_folder = session.project_id = session.project_name = None
                    session.info("project closed")
                elif argument:
                    session.open_project(argument)
                else:
                    session.info(f"project: {session.project_name or '-'}  code folder: {session.code_folder or '-'}")
            elif name == "model":
                self.model(argument)
            elif name == "effort":
                if argument not in EFFORTS:
                    session.info(f"effort: {session.effort} (choose one of: {', '.join(EFFORTS)})")
                else:
                    session.effort = argument
                    session.info(f"effort: {argument}")
            elif name == "plan" and self.plan_available():
                session.plan_mode = not session.plan_mode
                session.info(f"plan mode: {'on' if session.plan_mode else 'off'}")
            elif self.commands.handles(name):
                self.commands.run(name, argument)
            elif not self.commands.run_file_command(name, line):       # a file command or skill of the chat
                session.info(f"unknown command /{name} (see /help, /commands)", YELLOW)
        except EngineError as exc:
            session.error(exc.detail)
        return None

    def plan_available(self) -> bool:
        session = self.session
        if session.plan_field is None:
            fields = session.client.chat_body_fields()
            session.plan_field = next((f for f in PLAN_FIELDS if f in fields), "")
        return bool(session.plan_field)

    def list_chats(self) -> None:
        session = self.session
        self.last_list = session.client.list_conversations(project_id=session.project_id)[:20]
        if not self.last_list:
            session.info("no chats yet")
            return
        for index, chat in enumerate(self.last_list, 1):
            marker = "*" if chat.get("id") == session.conversation_id else " "
            when = str(chat.get("updated_at") or "")[:16].replace("T", " ")
            session.out.write(f"{marker}{index:>3}  {str(chat.get('id', ''))[:12]}  {when}  {chat.get('title', '')}\n")
        session.out.flush()

    def switch(self, argument: str) -> None:
        session = self.session
        if not argument:
            session.info("usage: /switch <id|number>")
            return
        target = argument
        if argument.isdigit() and 0 < int(argument) <= len(self.last_list):
            target = self.last_list[int(argument) - 1]["id"]
        else:
            candidates = self.last_list or session.client.list_conversations(project_id=session.project_id)
            matches = [c["id"] for c in candidates if str(c.get("id", "")).startswith(argument)]
            if len(matches) == 1:
                target = matches[0]
        self.show_conversation(target)

    def show_conversation(self, conversation_id: str) -> None:
        session = self.session
        conversation = session.client.get_conversation(conversation_id)
        session.conversation_id = conversation["id"]
        session.project_id = conversation.get("project_id") or session.project_id
        session.code_folder = conversation.get("code_folder") or None
        messages = [m for m in conversation.get("messages") or [] if m.get("role") in {"user", "assistant"}]
        session.info(f"chat: {conversation.get('title', '')} ({len(messages)} messages)", BOLD)
        for message in messages[-2:]:
            content = " ".join(str(message.get("content") or "").split())
            who = "you" if message["role"] == "user" else "carlegid"
            session.info(f"  {who}: {content[:300]}{'…' if len(content) > 300 else ''}")
        self.show_interrupted(conversation["id"])

    # -- crash-safe resume ----------------------------------------------------

    def interrupted(self, conversation_id: str) -> dict | None:
        try:
            return self.session.client.get(f"/api/chat/{conversation_id}/interrupted").get("interrupted")
        except (EngineError, AttributeError):          # older engine without the journal
            return None

    def show_interrupted(self, conversation_id: str) -> None:
        info = self.interrupted(conversation_id)
        if not info:
            return
        when = _local_time(str(info.get("interrupted_at") or ""))
        cause = "the engine was stopped" if info.get("reason") == "shutdown" else "computer shut down or engine stopped"
        if info.get("turn"):
            self.session.info(f"CarlEgid was interrupted at {when} while working ({cause}).", YELLOW)
            tool = info.get("last_tool") or {}
            if tool.get("name"):
                state = "completed" if tool.get("done") else "possibly incomplete"
                self.session.info(f"  last action: {tool['name']} ({state})")
            self.session.info("  /continue resumes it (or write \"continue\"), /dismiss forgets it")
        if info.get("jobs"):
            self.session.info(f"Interrupted jobs to start again: {', '.join(info['jobs'])} (/dismiss hides this)", YELLOW)

    def resume(self) -> None:
        session = self.session
        if not session.conversation_id:
            session.info("no chat to continue (use /switch or carlegid chat -c)")
            return
        if not (self.interrupted(session.conversation_id) or {}).get("turn"):
            session.info("nothing was interrupted in this chat: sending \"Continue\"")
        try:
            session.send("Continue", resume=True)
        except KeyboardInterrupt:
            session.info("interrupted")

    def dismiss(self) -> None:
        session = self.session
        if session.conversation_id:
            session.client.post(f"/api/chat/{session.conversation_id}/interrupted/dismiss", {})
            session.info("dismissed")

    def model(self, argument: str) -> None:
        session = self.session
        if argument:
            session.model = None if argument == "default" else argument
            session.info(f"model: {session.model or 'default'}")
            return
        names = [str(m.get("name")) for m in session.client.list_models() if m.get("name")]
        session.info(f"model: {session.model or 'default'}; available: auto, {', '.join(names)}")


def _local_time(iso: str) -> str:
    """HH:MM in local time for an ISO UTC instant of the engine (the date too when it is not today)."""
    try:
        moment = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso or "?"
    return moment.strftime("%H:%M" if moment.date() == datetime.now().astimezone().date() else "%Y-%m-%d %H:%M")


def cmd_chat(session: Session, args: argparse.Namespace, input_fn: Callable[[str], str] | None = None) -> int:
    try:
        session.client.get("/api/health")
    except EngineError as exc:
        if exc.status == 0:                     # engine not running: say it now, not at the first message
            session.error(exc.detail)
            return EXIT_ERROR
    if not _start(session, args):
        return EXIT_ERROR
    if input_fn is None:
        input_fn = input
        _setup_readline()
    try:
        return Repl(session, input_fn).run()
    except EngineError as exc:
        session.error(exc.detail)
        return EXIT_ERROR


def _setup_readline() -> None:
    try:
        import readline
    except ImportError:                       # not available on every platform: plain input()
        return
    try:
        readline.read_history_file(HISTORY_FILE)
    except OSError:
        pass
    readline.set_history_length(2000)

    def save() -> None:
        try:
            readline.write_history_file(HISTORY_FILE)
        except OSError:
            pass

    atexit.register(save)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None, *, stdin: TextIO | None = None, stdout: TextIO | None = None,
         stderr: TextIO | None = None, prompter: Prompter | None = _UNSET,
         input_fn: Callable[[str], str] | None = None) -> int:
    stdin, stdout, stderr = stdin or sys.stdin, stdout or sys.stdout, stderr or sys.stderr
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)      # unknown arguments: only the launchers pass them on
    if not args.command:
        parser.print_help(stderr)
        return EXIT_ERROR
    if extra and args.command not in LAUNCH_COMMANDS:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    if args.command in LAUNCH_COMMANDS:             # no engine address needed: the engine folder's launcher runs
        return cmd_launch(args, extra, stderr)
    if args.command in ("ask", "run", "chat"):
        try:
            headless.from_args(args)                 # the values are checked before anything runs
            headless.apply_cwd(args)                 # --cwd: the process moves there, the project folder too
        except ValueError as exc:
            parser.error(str(exc))
    if args.command == "run":                        # a coding task, a recipe or a model: which one, checked
        check_run(parser, args)
    if prompter is _UNSET and args.command not in ("acp", "mcp-serve", "mcp", "doctor", "review", "monitor", "connect",
                                                   "batch", "project", "delivery", "replay", "desktop"):   # batch: nobody answers
        interactive = _is_tty(stdin) or _is_tty(stderr)
        machine = args.json or getattr(args, "output_format", "text") != "text"
        prompter = tty_prompter() if interactive and not machine else None
    try:
        engine_url = args.engine or default_engine_url()
    except EngineError as exc:                       # e.g. a settings.yaml with a non-numeric engine_port
        stderr.write(f"error: {exc.detail}\n")
        return EXIT_ERROR
    if args.command == "acp":                       # stdout belongs to the protocol from here on
        from carlegid_cli.acp import run_acp
        return run_acp(engine_url, default_token(), stdin, args.remote or "", args.accept_host_key)
    if args.command == "mcp-serve":                 # stdout belongs to the protocol from here on
        from carlegid_cli.mcp_serve import run_mcp_serve
        return run_mcp_serve(engine_url, default_token(), args.folder, stdin, getattr(args, "http", None))
    client = EngineClient(engine_url, token=default_token())
    if args.command in (*training.COMMANDS, connectors.COMMAND):     # train / export / list-checkpoints, mcp (connectors)
        return training.run_command(client, args, stdout, stderr, prompter, connectors)
    if args.command == "review":
        from carlegid_cli.review import cmd_review
        try:
            return cmd_review(client, args, stdout, stderr, _is_tty(stdout))
        except KeyboardInterrupt:
            stderr.write("\n")
            return EXIT_ERROR
    if args.command in (monitor.COMMAND, connect.COMMAND, batch.COMMAND, project.COMMAND, delivery.COMMAND, replay.COMMAND, desktop.COMMAND):
        module = {m.COMMAND: m for m in (monitor, connect, project, delivery, replay, desktop)}.get(args.command, batch)   # PC-8.13
        return getattr(module, f"cmd_{args.command}")(client, args, stdout, stderr, stdin)
    if args.command == "doctor":
        from carlegid_cli.doctor import cmd_doctor
        color = _is_tty(stdout) and not os.environ.get("NO_COLOR") and not args.json
        return cmd_doctor(client, args, stdout, stderr, color)
    session = Session(client, args, stdout, stderr, prompter)
    try:
        if args.command == "ask":
            return cmd_ask(session, args, stdin)
        if args.command == "run":
            return cmd_run(session, args, stdin)
        return cmd_chat(session, args, input_fn)
    except KeyboardInterrupt:
        stderr.write("\n")
        return EXIT_ERROR
    except EngineError as exc:
        session.error(exc.detail)
        return EXIT_ERROR
