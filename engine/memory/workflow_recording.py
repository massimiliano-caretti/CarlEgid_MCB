"""
"Record a workflow into a skill": the owner starts a recording in a chat, does the steps in CarlEgid, stops it, and
CarlEgid PROPOSES a SKILL.md (name, description, steps with placeholders) on the usual proposal card
(engine/memory/proposals.py). Nothing is written before the owner confirms; confirmed, the skill becomes a portable
SKILL.md folder (engine/memory/agent_skills.py) in the chat's project (.agents/skills/<name>/) or, without a project,
in ~/.agents/skills/<name>/; an existing folder is never overwritten.

What a recording collects between start and stop (deterministic, no model call):
  - the owner's requests of the chat (its user messages),
  - the tool calls of the turns (commands run, files read and changed, tests, git...),
  - the commands typed in a terminal panel, when the client has one and sends them with the stop,
  - the owner's own actions in the chat's browser pane (GRK-07, a skill from a demonstration: engine/integrations/
    browser/pane_actions.py): the pages opened, the clicks and the texts, each named by the element's role and
    accessible name, in the order they happened among the chat's steps.
The concrete values become placeholders: the project folder is {project}, every file is {file_1}, {file_2}..., every
text typed on a page is {text_1}, {text_2}... and a secret field's (password, card, one-time code) is {secret_1}...:
what was typed is never kept, only that something was. A page keeps its address without the query string.

Recordings live in memory (one per chat and user; a restart forgets a recording in progress).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.memory.proposals import CONFIRMED, PENDING, attach_to_last_answer, proposal_card, proposal_store
from engine.core.service_views import ChatMemory, MemoryKnowledge


KIND_RECORDED_SKILL = "recorded_skill"
MAX_STEPS = 60
MAX_STEP_CHARS = 300
MAX_TERMINAL_COMMANDS = 200
MAX_BROWSER_STEPS = 200
NAME_WORDS = 5
SKILLS_FOLDER = ".agents/skills"
# How a tool call reads as a step (the argument it shows); the others are "Use <tool>"
COMMAND_TOOLS = {"run_shell": "command", "run_command": "command", "run_python": "code", "bash": "command"}
EDIT_TOOLS = {"edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch", "edit_notebook"}
READ_TOOLS = {"read_file", "file_outline", "list_directory", "find_files", "search_code", "code_navigation"}
PATH_KEYS = ("path", "file_path", "file", "target", "directory", "folder")
STOP_WORDS = frozenset({"the", "a", "an", "of", "to", "and", "in", "on", "for", "please", "il", "lo", "la", "i", "gli",
                        "le", "un", "una", "di", "del", "della", "e", "per", "con", "che", "mi", "puoi", "fammi"})


class WorkflowRecordingError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Recordings in progress
# --------------------------------------------------------------------------- #

@dataclass
class Recording:
    conversation_id: str
    user_id: str | None
    started_at: str                          # ISO time: the messages created from then on are the workflow
    project_root: str | None = None
    browser_steps: list[dict] = field(default_factory=list)   # the owner's own actions in the browser pane

    def add_browser_step(self, step: dict) -> None:
        if len(self.browser_steps) < MAX_BROWSER_STEPS:
            self.browser_steps.append({**step, "at": utc_now_iso()})


class WorkflowRecorder:
    def __init__(self):
        self._lock = threading.Lock()
        self._active: dict[tuple[str, str | None], Recording] = {}

    def start(self, conversation_id: str, user_id: str | None, project_root: str | None = None) -> Recording:
        """A new recording of the chat (one already running starts again from now)."""
        recording = Recording(conversation_id, user_id, utc_now_iso(), project_root)
        with self._lock:
            self._active[(conversation_id, user_id)] = recording
        return recording

    def get(self, conversation_id: str, user_id: str | None) -> Recording | None:
        with self._lock:
            return self._active.get((conversation_id, user_id))

    def stop(self, conversation_id: str, user_id: str | None) -> Recording | None:
        with self._lock:
            return self._active.pop((conversation_id, user_id), None)


def recorder_of(services: MemoryKnowledge) -> WorkflowRecorder:
    """The recorder of the engine (created on first use, kept on the services)."""
    recorder = getattr(services, "workflow_recorder", None)
    if recorder is None:
        recorder = WorkflowRecorder()
        try:
            services.workflow_recorder = recorder
        except AttributeError:                       # read-only service views (tests)
            pass
    return recorder


# --------------------------------------------------------------------------- #
# From the recorded messages to the steps
# --------------------------------------------------------------------------- #

@dataclass
class Placeholders:
    """Concrete values -> {project}, {file_1}, ... (the same value always gets the same placeholder)."""
    project_root: str | None = None
    files: dict[str, str] = field(default_factory=dict)
    texts: int = 0
    secrets: int = 0

    def typed(self, secret: bool) -> str:
        """A new placeholder for a text typed on a page (its content is never recorded)."""
        if secret:
            self.secrets += 1
            return f"{{secret_{self.secrets}}}"
        self.texts += 1
        return f"{{text_{self.texts}}}"

    def path(self, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return text
        relative = self._relative(text)
        if relative not in self.files:
            self.files[relative] = f"{{file_{len(self.files) + 1}}}"
        return self.files[relative]

    def _relative(self, text: str) -> str:
        if self.project_root:
            try:
                return Path(text).resolve().relative_to(Path(self.project_root).resolve()).as_posix()
            except (ValueError, OSError):
                pass
        return text

    def text(self, value: str) -> str:
        """A command or a request with the known files and the project folder replaced."""
        out = str(value or "")
        for relative, placeholder in sorted(self.files.items(), key=lambda item: -len(item[0])):
            if self.project_root:
                out = out.replace(str(Path(self.project_root) / relative), placeholder)
            out = out.replace(relative, placeholder)
        if self.project_root:
            out = out.replace(str(self.project_root).rstrip("/"), "{project}")
        return out


def _clip(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= MAX_STEP_CHARS else text[:MAX_STEP_CHARS - 1].rstrip() + "…"


def _paths_of(arguments: dict) -> list[str]:
    found = [str(arguments[key]) for key in PATH_KEYS if isinstance(arguments.get(key), str) and arguments[key]]
    for edit in arguments.get("edits") or []:                          # multi-file edits
        if isinstance(edit, dict):
            found += _paths_of(edit)
    return found


def _tool_step(name: str, arguments: dict, holders: Placeholders) -> str | None:
    if name in COMMAND_TOOLS:
        command = str(arguments.get(COMMAND_TOOLS[name]) or "").strip()
        return f"Run `{_clip(holders.text(command))}`" if command else None
    paths = [holders.path(path) for path in _paths_of(arguments)]
    if name in EDIT_TOOLS:
        return f"Edit {', '.join(paths)}" if paths else "Edit the files of the task"
    if name in READ_TOOLS:
        query = arguments.get("query") or arguments.get("pattern") or ""
        what = ", ".join(paths) or (f"`{_clip(holders.text(str(query)))}`" if query else "the project")
        return f"Look at {what} ({name})"
    if name == "run_tests":
        target = " ".join(str(arguments.get(key) or "") for key in ("path", "pattern", "args")).strip()
        return f"Run the tests{f' ({_clip(holders.text(target))})' if target else ''}"
    if name.startswith("git_"):
        return f"Git: {name[4:].replace('_', ' ')}"
    return f"Use {name}"


def _page(url: str) -> str:
    """A page's address without its query string and fragment (they carry the values of one run)."""
    return str(url or "").split("#", 1)[0].split("?", 1)[0]


def _browser_step(step: dict, holders: Placeholders) -> str | None:
    action = step.get("action")
    what = f"the {step.get('role') or 'element'} «{step['name']}»" if step.get("name") else ""
    if action == "open":
        return f"In the browser, open {_page(step.get('url', ''))}" if step.get("url") else None
    if action == "click":
        return f"In the browser, click {what}" if what else "In the browser, click (the recording could not name the element: check it)"
    if action == "text":
        value = holders.typed(bool(step.get("secret")))
        return f"In the browser, type {value} into {what or 'the focused field'}"
    if action == "key":
        return f"In the browser, press {step.get('key')}" if step.get("key") else None
    if action in ("back", "forward", "reload"):
        return f"In the browser, {'go ' + action if action != 'reload' else 'reload the page'}"
    return None


def collect_steps(messages: list[dict], started_at: str, project_root: str | None,
                  terminal_commands: list[str] | None = None,
                  browser_steps: list[dict] | None = None) -> tuple[list[str], list[str], Placeholders]:
    """(requests, steps, placeholders) of the messages created since started_at and of the owner's own actions in
    the browser pane, in the order they happened (consecutive repeats merged)."""
    holders = Placeholders(project_root)
    requests, steps = [], []
    recorded = [message for message in messages if str(message.get("created_at") or "") >= started_at]
    for message in recorded:                     # the files first: requests then read with their placeholders
        for call in message.get("tool_calls") or []:
            arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
            for path in _paths_of(arguments):
                holders.path(path)
    events = [(str(message.get("created_at") or ""), 0, message) for message in recorded]
    events += [(str(step.get("at") or ""), 1, step) for step in (browser_steps or [])]
    for _, source, message in sorted(events, key=lambda event: (event[0], event[1])):
        if source == 1:
            step = _browser_step(message, holders)
            if step and (not steps or steps[-1] != step or "type {" in step):
                steps.append(step)
            continue
        if message.get("role") == "user" and str(message.get("content") or "").strip():
            requests.append(_clip(holders.text(message["content"])))
            steps.append(f"Ask: {requests[-1]}")
        for call in message.get("tool_calls") or []:
            arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
            step = _tool_step(str(call.get("name") or ""), arguments, holders)
            if step and (not steps or steps[-1] != step):
                steps.append(step)
    for command in (terminal_commands or [])[:MAX_TERMINAL_COMMANDS]:
        if str(command or "").strip():
            step = f"In the terminal: `{_clip(holders.text(command))}`"
            if not steps or steps[-1] != step:
                steps.append(step)
    return requests, steps[:MAX_STEPS], holders


# --------------------------------------------------------------------------- #
# The proposed SKILL.md
# --------------------------------------------------------------------------- #

def skill_name_of(requests: list[str]) -> str:
    from engine.memory.agent_skills import skill_name

    first = re.sub(r"\{[a-z0-9_]+\}", " ", requests[0] if requests else "")      # placeholders are not names
    words = [word for word in re.findall(r"[A-Za-z0-9]+", first)
             if word.lower() not in STOP_WORDS][:NAME_WORDS]
    return skill_name("-".join(words)) or "recorded-workflow"


def skill_markdown(name: str, description: str, steps: list[str], holders: Placeholders) -> str:
    head = yaml.safe_dump({"name": name, "description": description}, sort_keys=False, allow_unicode=True,
                          width=10_000).strip()
    inputs = (["- `{project}`: the project folder"] if holders.project_root else []) + [
        f"- `{placeholder}`: a file of the task (recorded: `{relative}`)" for relative, placeholder in holders.files.items()]
    inputs += [f"- `{{text_{n}}}`: a value to type on the page (what was typed is not recorded)"
               for n in range(1, holders.texts + 1)]
    inputs += [f"- `{{secret_{n}}}`: a secret to ask the user for at run time (never written anywhere)"
               for n in range(1, holders.secrets + 1)]
    body = [f"# {name}", "", description, ""]
    if inputs:
        body += ["## Inputs", "", *inputs, ""]
    body += ["## Steps", "", *(f"{number}. {step}" for number, step in enumerate(steps, 1)), "",
             "Replace the placeholders with the values of the task; check each result before the next step."]
    if holders.texts or holders.secrets or any(step.startswith("In the browser") for step in steps):
        body += ["In the browser: when an element a step names is not on the page, stop at that step and say which "
                 "element is missing; never guess another one."]
    return f"---\n{head}\n---\n\n" + "\n".join(body) + "\n"


async def propose_recorded_skill(services: ChatMemory, recording: Recording, terminal_commands: list[str] | None,
                                 emit=None) -> dict | None:
    """The proposal card of the recorded workflow (None when nothing was recorded); never writes the skill."""
    messages = services.conversations.list_messages(recording.conversation_id)
    requests, steps, holders = collect_steps(messages, recording.started_at, recording.project_root, terminal_commands,
                                             recording.browser_steps)
    if not steps:
        return None
    name = skill_name_of(requests)
    description = (f"Recorded workflow: {requests[0]}" if requests else "Recorded workflow")[:300]
    proposal = proposal_store(services).create(
        KIND_RECORDED_SKILL, recording.user_id, recording.conversation_id, name, description=description,
        steps=steps, skill_md=skill_markdown(name, description, steps, holders), project_root=recording.project_root,
        target_label=f"{SKILLS_FOLDER}/{name}/SKILL.md" if recording.project_root else f"~/{SKILLS_FOLDER}/{name}/SKILL.md")
    await attach_to_last_answer(services, recording.conversation_id, proposal_card(proposal), emit)
    return proposal


def is_recorded_skill(proposal: dict[str, Any] | None) -> bool:
    return bool(proposal) and proposal.get("kind") == KIND_RECORDED_SKILL


def confirm_recorded_skill(services: MemoryKnowledge, proposal_id: str, user_id: str | None, text: str | None = None,
                           home: Path | None = None) -> dict:
    """Writes the SKILL.md folder (text: an edited name); the proposal becomes confirmed. Owner only (the route)."""
    from engine.memory.agent_skills import NAME_PATTERN, skill_name, write_skill_folder

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if not is_recorded_skill(proposal) or proposal.get("user_id") != user_id:
        raise WorkflowRecordingError(msg("Proposal not found"))
    if proposal.get("status") != PENDING:
        raise WorkflowRecordingError(msg("This proposal is no longer pending ({status})", status=proposal.get("status")))
    name = skill_name(text) if text and text.strip() else str(proposal.get("text") or "")
    if not NAME_PATTERN.match(name):
        raise WorkflowRecordingError(msg("Skill name not valid: letters, digits, - and _ only"))
    content = str(proposal.get("skill_md") or "")
    old = str(proposal.get("text") or "")
    if name != old:                                  # the edited name goes into the frontmatter and the title
        content = content.replace(f"name: {old}\n", f"name: {name}\n", 1).replace(f"# {old}\n", f"# {name}\n", 1)
    root = Path(proposal["project_root"]) if proposal.get("project_root") else (home or Path.home())
    target = root / SKILLS_FOLDER / name
    try:
        write_skill_folder({"SKILL.md": content}, target)
    except FileExistsError as exc:
        raise WorkflowRecordingError(msg("A skill with this name already exists: {path}", path=str(target))) from exc
    return store.resolve(proposal_id, CONFIRMED, text=name, written=str(target / "SKILL.md")) or proposal
