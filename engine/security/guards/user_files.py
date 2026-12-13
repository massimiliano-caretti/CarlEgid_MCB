"""
Whose file is it? The ownership rule of the deletion guard (settings: safety.deletion_guard).

CarlEgid never deletes, empties or removes a USER file or folder without the user's explicit confirmation. A path is
CarlEgid's own (deleting it needs no confirmation) only when it is:

  - inside the regenerable parts of CarlEgid's data folder (OWN_DATA_FOLDERS: caches, logs, traces, indexes,
    verification work folders, snapshots, CarlEgid's own worktrees and benchmark runs, and *.log files at its top).
    The rest of the data folder holds the user's things and is the user's: the chat history database, memories,
    secrets, backups, restore points, voices, personas, saved prompts, the domain agents' records, the chats'
    working folders (data/workspace/<chat>: outputs and downloads delivered earlier), the chats' files (data/files:
    uploads and generated files) and the trash (data/trash: the recovery copies of approved deletes);
  - inside the CarlEgid-made parts of the chat's working folder: scripts/ (the scripts run_python saves), logs/ and
    the scratch folder ($CARLEGID_SCRATCH, throwaway experiments);
  - created by CarlEgid during the CURRENT turn: a new file of the turn's restore point (write_file / edit tools,
    checkpoints.turn_changes with no original) or a file a command of this turn created (recorded by the dynamic
    snapshot, deletion_net.py, through note_created). Files created in earlier turns were delivered: the user's.

Everything else (the open project, the chat's outputs, approved outside folders, HOME, /tmp files CarlEgid did not
create in this turn) is the user's.

The turn registry is keyed by the restore points' per-turn token (checkpoints.CheckpointStore.turn_token): a new turn
starts with an empty registry, without any hook in the agent loop.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Iterable

from engine.core.service_views import PermissionsSandbox, SettingsView

logger = logging.getLogger(__name__)

WORKSPACE_OWN_FOLDERS = ("scripts", "logs", "scratch")    # parts of a chat's working folder that CarlEgid makes
SNAPSHOT_FOLDER = "deletion_snapshots"
# The ONLY parts of the data folder CarlEgid may delete without asking (confirmed by the owner): things it makes and
# can make again, so deleting them loses nothing of the user's. Every other entry of the data folder (chat history
# database, memory, secrets, backups, checkpoints, files, workspace, trash, voices, skills, tls, run, the settings and
# statistics JSON files...) always asks. Adding a folder here is a deliberate decision: the list is pinned by
# tests/unit/security/guards/test_secdec_own_data_folders.py.
OWN_DATA_FOLDERS = ("cache", "logs", "traces", "verification", "repo_index", "llamacpp_slots", SNAPSHOT_FOLDER,
                    "worktrees", "arenas", "bench", "eval")
MAX_CREATED_PER_TURN = 50_000

_lock = threading.Lock()
# conversation id -> (turn token, real paths created by CarlEgid's commands in that turn)
_created: dict[str, tuple[str, set[str]]] = {}


def safety_settings(services: SettingsView | None) -> Any:
    """The safety section (defaults when the services carry an older settings object)."""
    from engine.core.settings import SafetySettings

    settings = getattr(services, "settings", None)
    return getattr(settings, "safety", None) or SafetySettings()


def guard_enabled(services: SettingsView | None) -> bool:
    return bool(getattr(safety_settings(services), "deletion_guard", True))


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(path))))


def _under(path: Path, root: Path | None) -> bool:
    if root is None:
        return False
    return path == root or path.is_relative_to(root)


def _turn_token(services: PermissionsSandbox, conversation_id: str) -> str:
    checkpoints = getattr(services, "checkpoints", None)
    try:
        return str(checkpoints.turn_token(conversation_id)) if checkpoints is not None else ""
    except Exception:
        return ""


def note_created(services: PermissionsSandbox, conversation_id: str, paths: Iterable[Path | str]) -> None:
    """Paths CarlEgid created during the current turn (deleting them later in the same turn needs no confirmation)."""
    if not conversation_id:
        return
    token = _turn_token(services, conversation_id)
    with _lock:
        current = _created.get(conversation_id)
        if current is None or current[0] != token:
            current = (token, set())
            _created[conversation_id] = current
        for path in paths:
            if len(current[1]) >= MAX_CREATED_PER_TURN:
                break
            current[1].add(str(_real(path)))


def created_this_turn(services: PermissionsSandbox, conversation_id: str, path: Path | str) -> bool:
    """True when CarlEgid created the path in the current turn (a command of the turn, or an editing tool)."""
    if not conversation_id:
        return False
    real = _real(path)
    token = _turn_token(services, conversation_id)
    with _lock:
        current = _created.get(conversation_id)
        if current is not None and current[0] == token:
            text = str(real)
            if text in current[1] or any(text.startswith(created + os.sep) for created in current[1]
                                         if Path(created).is_dir() and not Path(created).is_symlink()):
                return True
    checkpoints = getattr(services, "checkpoints", None)
    if checkpoints is None:
        return False
    try:
        return any(original is None and _real(changed) == real for changed, original in
                   checkpoints.turn_changes(conversation_id))
    except Exception:
        return False


def created_paths(services: PermissionsSandbox, conversation_id: str) -> list[Path]:
    """The paths CarlEgid created in the current turn (commands of the turn and editing tools)."""
    if not conversation_id:
        return []
    token = _turn_token(services, conversation_id)
    with _lock:
        current = _created.get(conversation_id)
        found = [Path(text) for text in current[1]] if current is not None and current[0] == token else []
    checkpoints = getattr(services, "checkpoints", None)
    if checkpoints is not None:
        try:
            found += [_real(changed) for changed, original in checkpoints.turn_changes(conversation_id)
                      if original is None]
        except Exception:
            pass
    return list(dict.fromkeys(found))


def data_dir_of(services: SettingsView | None) -> Path | None:
    paths = getattr(getattr(services, "settings", None), "paths", None)
    return _real(paths.data_dir) if paths is not None else None


def carlegid_owned(path: Path | str, *, services: PermissionsSandbox | None = None, workspace: Path | None = None,
                   conversation_id: str = "") -> bool:
    """True when the path is CarlEgid's own (see the module docstring); every other path is the user's."""
    real = _real(path)
    if workspace is not None:
        own = _real(workspace)
        if any(_under(real, own / folder) for folder in WORKSPACE_OWN_FOLDERS):
            return True
    data = data_dir_of(services) if services is not None else None
    if data is not None and _under(real, data) and real != data:
        relative = real.relative_to(data).parts
        if relative[0] in OWN_DATA_FOLDERS or (len(relative) == 1 and relative[0].endswith(".log")
                                               and not real.is_dir()):
            return True
    if services is not None and conversation_id and created_this_turn(services, conversation_id, real):
        return True
    return False


def own_folders(services: SettingsView | None, workspace: Path | None) -> list[Path]:
    """CarlEgid's own folders inside the trees the snapshot watches (never snapshotted, never restored)."""
    folders = [_real(workspace) / name for name in WORKSPACE_OWN_FOLDERS] if workspace is not None else []
    data = data_dir_of(services) if services is not None else None
    if data is not None:
        folders.append(data)                 # a project containing CarlEgid's data folder: data/ is not the project's
    return folders


def free_stem(folder: Path, stem: str, suffixes: Iterable[str]) -> str:
    """
    <stem>, or <stem>_2, <stem>_3... so that none of <folder>/<stem><suffix> exists yet: a tool writing into the chat's
    outputs never overwrites a file delivered earlier (the deletion guard: earlier outputs are the user's).
    """
    from engine.storage.output_names import free_stem as shared_free_stem

    return shared_free_stem(folder, stem, suffixes)


def render_preview(target: Path, render: Any, scratch: Path | None = None) -> Path:
    """
    A preview image regenerated from a source (inspect_file of a 3D / MIDI / score / Fritzing / geo file): rendered
    first into the scratch folder (or a temporary folder), then delivered to `target` in outputs/ only when that name
    is free. An existing file with the very same bytes is kept as it is (nothing written); an existing file that
    differs is never overwritten: the new rendering gets a fresh name (free_stem). Returns where the preview is.
    render(path) writes the image at path (its return value is ignored).
    """
    import filecmp
    import shutil
    import tempfile
    import uuid

    own_folder = scratch is None
    folder = Path(tempfile.mkdtemp(prefix="carlegid-preview-")) if own_folder else Path(scratch)
    folder.mkdir(parents=True, exist_ok=True)
    rendered = folder / f".preview-{uuid.uuid4().hex}{target.suffix}"
    try:
        render(rendered)
        if not rendered.is_file():
            raise OSError(f"no preview was rendered for {target.name}")
        if target.exists():
            if target.is_file() and filecmp.cmp(rendered, target, shallow=False):
                return target                                        # the same image is already there
            target = target.parent / f"{free_stem(target.parent, target.stem, [target.suffix])}{target.suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(rendered), str(target))
        return target
    finally:
        rendered.unlink(missing_ok=True)
        if own_folder:
            shutil.rmtree(folder, ignore_errors=True)
