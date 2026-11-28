"""
Repair of mistyped paths for the tools that only READ or LIST (list_directory, read_file, find_files, search_code).

Small models copy long paths badly: a hex character of the chat folder's id dropped, spaces before a "/", a short
name such as "outputs/plot.png" written while a project is open. The tool then answered only "not a folder" and the
model looped. When the path given does not exist, repair_read_path tries, in order:

  1. whitespace removed around the separators and at the ends of the components ("<id> /outputs" -> "<id>/outputs");
     a component that would become "." or ".." is never produced (no new way out of a folder)
  2. a "data/workspace/<id>" component (absolute, or relative to the install / data folder) whose <id> is not an
     existing folder but is within edit distance 2 of the CURRENT chat's id -> the current chat's working folder.
     Only the current chat: another chat's folder (existing id) is never repaired, and a mistyped id never lands
     in another chat
  3. a relative path starting with one of the chat folders (outputs, downloads, scripts) when neither the folder
     the tool resolves from nor the open project has an entry with that name -> the chat's own folder
     (project first, then the chat)

The repaired path is used only if it exists, is not inside another chat's folders (working folder or attachments)
and, for a network user, is inside their chats; the tool
then prefixes its answer with "(path corrected: <real path>)". Tools that write or delete never use a repaired path:
missing_path_hint() only names it in their error ("did you mean ..."), with the closest existing names of the
nearest existing parent folder and the chat's folder, so the model fixes the path on its next step.

Tools opt in with Tool.repairs_read_paths: their target_paths() (path permission rules, sensitive-path
confirmation) then see the same repaired path that run() uses. Setting agent.read_path_repair (default on); off ->
the paths and the error texts are the ones of before.
"""

from __future__ import annotations

import difflib
import os
from pathlib import Path

from engine.tools.framework.base import ToolContext, path_note
from engine.tools.framework.path_nearby import nearby
from engine.core.service_views import SettingsView

# Folders of a chat's working folder the model is told about (ToolContext.workspace creates them)
CHAT_FOLDERS = ("outputs", "downloads", "scripts")
MAX_ID_DISTANCE = 2
MAX_SUGGESTIONS = 5
MAX_SCANNED_NAMES = 5000


def repair_enabled(context: ToolContext) -> bool:
    try:
        services: SettingsView = context.services
        return bool(getattr(services.settings.agent, "read_path_repair", True))
    except AttributeError:
        return False


def edit_distance(a: str, b: str, limit: int = MAX_ID_DISTANCE) -> int:
    """Levenshtein distance, stopping early above `limit` (returns limit + 1 then)."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, char_b in enumerate(b, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _unquote(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return text


def strip_component_spaces(text: str) -> str | None:
    """Whitespace removed at the ends of every component (None when nothing changes or a component would become . / ..)."""
    parts = text.split("/")
    stripped = [part.strip() for part in parts]
    if stripped == parts:
        return None
    if any(new in (".", "..") and new != old for new, old in zip(stripped, parts)):
        return None
    leading = "/" if text.startswith("/") else ""
    return leading + "/".join(part for part in stripped if part)


def _workspace_roots(context: ToolContext) -> list[Path]:
    """Lexical forms of the folder holding the chats' working folders (configured, real, the install's data/)."""
    from engine.core.settings import PROJECT_ROOT

    services: SettingsView = context.services
    configured = Path(os.path.abspath(services.settings.paths.workspace_dir))
    roots = [configured, Path(os.path.realpath(configured)), PROJECT_ROOT / "data" / "workspace"]
    from engine.storage import media_home
    if media_home.governs(services.settings.paths.data_dir):   # every home's media/workspace (engine/storage/media_home.py)
        roots += [Path(os.path.abspath(base)) for base in media_home.chat_bases(services.settings.paths.data_dir,
                                                                                  "workspace")]
    return list(dict.fromkeys(roots))


def _current_chat_target(lexical: Path, text: str, context: ToolContext) -> Path | None:
    """The path moved into the current chat's folder when its workspace id is the current one or a typo of it."""
    current = context.workspace
    rest: tuple[str, ...] | None = None
    workspace_root: Path | None = None
    parts = Path(text).parts
    services: SettingsView = context.services
    if not os.path.isabs(text) and len(parts) > 2 and parts[:2] == ("data", "workspace"):
        # A relative "data/workspace/<id>/..." means CarlEgid's data folder whatever the tool's base folder (the open
        # project, or the chat's own working folder: joined to it, the lexical form would fall inside the chat folder)
        rest, workspace_root = parts[2:], Path(services.settings.paths.workspace_dir)
    else:
        for root in _workspace_roots(context):
            if lexical.is_relative_to(root) and lexical != root:
                rest, workspace_root = lexical.relative_to(root).parts, root
                break
    if not rest or workspace_root is None:
        return None
    chat_id = rest[0]
    if chat_id != current.name:
        configured = Path(services.settings.paths.workspace_dir)
        if (workspace_root / chat_id).exists() or (configured / chat_id).exists() or \
                any((root / chat_id).exists() for root in _workspace_roots(context)):
            return None                                  # another chat's folder: never redirected
        if edit_distance(chat_id, current.name) > MAX_ID_DISTANCE:
            return None
    return current.joinpath(*rest[1:])


_CHAT_ID_TOKEN = r"([0-9A-Za-z_-]{8,64})(?=[/\\\s'\"`)]|$)"


def repair_chat_ids_in_text(text: str, context: ToolContext) -> tuple[str, str]:
    """
    A command or a script whose chat-folder path has a mistyped id (".../data/workspace/<typo>/outputs/x.wav"):
    the id replaced by the CURRENT chat's id, under the same rules as repair_read_path (the typo is not an existing
    folder, is within edit distance 2 of the current id; another chat's folder is never touched). Returns the text
    and a note for the answer ("" when nothing changed). Setting agent.read_path_repair off -> the text as it is.
    """
    import re

    if not text or not repair_enabled(context):
        return text, ""
    folder = context.workspace
    current = folder.name
    services: SettingsView = context.services
    configured = Path(services.settings.paths.workspace_dir)
    prefixes = [str(root) for root in _workspace_roots(context)] + ["data/workspace"]
    parent = os.path.abspath(folder.parent)
    fixed: dict[str, str] = {}

    def replace(match: re.Match) -> str:
        chat_id = match.group(2)
        if chat_id == current or edit_distance(chat_id, current) > MAX_ID_DISTANCE:
            return match.group(0)
        if (configured / chat_id).exists() or any((Path(prefix) / chat_id).exists() for prefix in prefixes[:-1]):
            return match.group(0)                        # another chat's folder: never redirected
        fixed[chat_id] = current
        root = match.group(1)[:-1]
        if os.path.isabs(root) and os.path.abspath(root) != parent:   # a root of before: the chat's real folder now
            return str(folder)
        return match.group(1) + current

    for prefix in sorted(set(prefixes), key=len, reverse=True):
        text = re.sub("(" + re.escape(prefix) + r"[/\\])" + _CHAT_ID_TOKEN, replace, text)
    if not fixed:
        return text, ""
    typos = ", ".join(sorted(fixed))
    return text, f"(chat folder corrected: the id {typos} written in the path is not a folder; this chat's id {current} was used)"


def _short_name_target(text: str, base: Path, context: ToolContext) -> Path | None:
    """"outputs/x.png" -> the chat's outputs/x.png when the base folder and the open project have no "outputs"."""
    if os.path.isabs(text) or text.startswith("~"):
        return None
    parts = Path(text).parts
    if not parts or parts[0] not in CHAT_FOLDERS:
        return None
    for folder in (base, context.project_root):
        if folder is not None and os.path.lexists(os.path.join(folder, parts[0])):
            return None                                  # the project's own entry wins
    return context.workspace.joinpath(*parts)


def _allowed(path: Path, context: ToolContext) -> bool:
    """A repair never lands in another chat's folders (nor outside a network user's chats)."""
    services: SettingsView = context.services
    paths = services.settings.paths
    own = [context.workspace, Path(os.path.realpath(paths.files_dir)) / context.conversation_id]
    for root in [*_workspace_roots(context), Path(os.path.abspath(paths.files_dir))]:
        real_root = Path(os.path.realpath(root))
        if path.is_relative_to(real_root) and not any(path.is_relative_to(folder) for folder in own):
            return False
    if not getattr(context, "restricted", False):
        return True
    from engine.tools.framework.access_guard import path_allowed

    return path_allowed(path, context)


def repair_candidate(raw: str, base: Path, context: ToolContext) -> Path | None:
    """The first EXISTING repaired form of a path that does not exist (None: no repair applies)."""
    text = os.path.expanduser(_unquote(str(raw or "")))
    if not text:
        return None
    texts = [text]
    stripped = strip_component_spaces(text)
    if stripped:
        texts.insert(0, stripped)
    candidates: list[Path] = []
    for form in texts:
        lexical = Path(os.path.normpath(form if os.path.isabs(form) else os.path.join(base, form)))
        if form is not text:
            candidates.append(lexical)
        project = getattr(context, "project_root", None)
        if project:                                     # the project's path written wrong (paths.py)
            from engine.coding.workspace.paths import guessed_project_path, without_project_name
            project = Path(project)
            inside = (guessed_project_path(Path(form), project) if os.path.isabs(form)
                      else without_project_name(form, project))
            if inside is not None and inside != form:
                candidates.append(Path(os.path.normpath(os.path.join(project, inside))))
        candidates += [target for target in (_current_chat_target(lexical, form, context),
                                             _short_name_target(form, base, context)) if target is not None]
    for candidate in candidates:
        real = Path(os.path.realpath(candidate))
        if real.exists() and _allowed(real, context):
            return real
    return None


def repair_read_path(raw: str, resolved: Path, base: Path, context: ToolContext) -> tuple[Path, str]:
    """
    For a READ / LIST tool: (path to use, note to prefix to the answer). `resolved` is the tool's own resolution of
    `raw`; it is returned unchanged (note "") when it exists, when nothing repairs it or when the setting is off.
    """
    if resolved.exists() or not repair_enabled(context):
        return resolved, ""
    try:
        repaired = repair_candidate(raw, base, context)
        if repaired is None:                         # the nearest existing path by its names (path_nearby.py)
            near = nearby(resolved, _open_project(context))
            repaired = near if near is not None and _allowed(near, context) else None
    except (OSError, ValueError):
        repaired = None
    if repaired is None:
        return resolved, ""
    return repaired, f"(path corrected: {repaired}{path_note(repaired)})\n"


def _open_project(context: ToolContext) -> Path | None:
    """The project open in this coding turn (None without one, or when the project is the chat's own folder)."""
    project = getattr(context, "project_root", None)
    if not project:
        return None
    project = Path(project)
    if project.resolve() == Path(context.workspace).resolve():
        return None
    return project


def _nearest_parent(path: Path) -> tuple[Path, str]:
    """The nearest existing ancestor of a missing path and the name of the first missing component below it."""
    missing = path.name
    parent = path.parent
    while not parent.is_dir() and parent != parent.parent:
        missing, parent = parent.name, parent.parent
    return parent, missing


def missing_path_hint(raw: str, resolved: Path, base: Path, context: ToolContext, write: bool = False) -> str:
    """
    Text appended to a "not found / not a folder" error: the repaired path for a write tool ("did you mean"), the
    closest names in the nearest existing parent, and the chat's folder ("" when the setting is off).
    """
    if not repair_enabled(context):
        return ""
    notes: list[str] = []
    project = _open_project(context)
    try:
        near = nearby(resolved, project)
        if near is not None and _allowed(near, context) and near != resolved:
            notes.append(f"the nearest existing path is {near}{path_note(near)}")
        if write:
            candidate = repair_candidate(raw, base, context)
            if candidate is not None and candidate != resolved:
                notes.append(f"did you mean {candidate}{path_note(candidate)}? (not used: check the path and retry)")
        parent, missing = _nearest_parent(resolved)
        private = {Path(os.path.realpath(root)) for root in _workspace_roots(context)}
        services: SettingsView = context.services
        private.add(Path(os.path.realpath(services.settings.paths.files_dir)))
        real_parent = Path(os.path.realpath(parent))
        if real_parent in private:
            names = [context.workspace.name]                 # never list the other chats' folders
        elif not _allowed(real_parent, context):
            names = []                                       # another chat's folder, or outside a network user's chats
        else:
            names = []
            with os.scandir(parent) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) >= MAX_SCANNED_NAMES:
                        break
        close = difflib.get_close_matches(missing, names, n=MAX_SUGGESTIONS, cutoff=0.5) if missing else []
        if close:
            notes.append(f"closest names in {parent}: " + ", ".join(close))
        workspace = context.workspace
        project = getattr(context, "project_root", None)
        if project:
            # a coding chat: the open project is where the work goes; naming only CarlEgid's own folder here led the
            # model to build the whole project inside data/workspace/<chat> instead of the folder open in the editor
            notes.append(f"the open project is {project}{path_note(Path(project))}: write the project's files there "
                         f"(CarlEgid's own folder of this chat, {workspace}, is only for scratch work)")
        else:
            notes.append(f"this chat's folder is {workspace}{path_note(workspace)} (subfolders: "
                         + ", ".join(f"{name}/" for name in CHAT_FOLDERS) + ")")
    except (OSError, ValueError):
        return ""
    return ". " + "; ".join(notes)
