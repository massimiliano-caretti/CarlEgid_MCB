"""
Every ComfyUI run leaves nothing in ComfyUI's own folders (the owner, 2026-11-24 for the temporary chats, 2026-11-25
for every chat: each file in the folder of the person, or of CarlEgid, who makes it). ComfyUI writes from its own
process, so for each run_comfy_workflow call:

  1. up front, one folder named for this run alone (manifest.TREE_PREFIX + 32 hex digits) is written down for each of
     ComfyUI's output/, temp/ and input/: in a temporary chat's manifest, else in CarlEgid's ledger
     (leftovers.py); whatever happens next (a crash, a timeout, the engine stopped) the next sweep removes them;
  2. the workflow's save nodes write into that folder (every "filename_prefix" gets the folder in front: ComfyUI keeps
     a prefix's folders inside its output or temp folder) and the uploads go to input/<that folder>/;
  3. after the download into the chat's own folder (its home's media folder, engine/storage/media_home.py): the files
     the prompt produced (its history's outputs, also a preview elsewhere in temp/: written down before it is
     removed), the three folders, and the prompt in ComfyUI's queue and history are removed;
  4. what could not be removed stays written down: a temporary chat says it in the tool's result (its end tries
     again), an ordinary chat logs it and the sweep (each new run, the checkup, the cleanup command) tries again.

Why run folders and not --output-directory / --input-directory / --temp-directory on a staging folder: they work the
same for a ComfyUI that CarlEgid did not start (its folders read from its own command line, GET /system_stats), two
runs never share a folder (one removal can never take another run's file), the folder is written down before the
run starts (a crash leaves nothing unknown), and a staging folder would still have to be emptied after each run.
A ComfyUI on another computer: an ordinary run still works (run folders, prompt forgotten through the API; its copies
stay on that computer, said in the log); a temporary chat does not generate there.
"""

from __future__ import annotations

import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from engine.core import temporary_scope
from engine.integrations.comfyui import leftovers
from engine.integrations.comfyui.comfyui_client import ComfyUIError
from engine.integrations.comfyui.folders import Folders, of_server
from engine.storage.temporary_chat import manifest

logger = logging.getLogger(__name__)

REMOTE = ("this is a temporary chat and ComfyUI runs on another computer: its copy of what it makes would stay there, "
          "so nothing is generated. Tell the person; an ordinary chat can generate it")


class ComfyRun:
    """One run_comfy_workflow call (module docstring). layout: the temporary chat's, None for an ordinary chat."""

    def __init__(self, client: Any, folders: Folders | None, layout: Any = None, data_dir: Path | None = None) -> None:
        self.client, self.folders, self.layout, self.data_dir = client, folders, layout, data_dir
        self.token = manifest.TREE_PREFIX + uuid.uuid4().hex
        self.prompt_id = ""
        self.refs: list[dict] = []

    @classmethod
    async def begin(cls, client: Any, comfy_settings: Any, data_dir: Path | str | None = None) -> "ComfyRun":
        """The run of the work running now (ComfyUIError: a temporary chat with a ComfyUI of another computer)."""
        layout = temporary_scope.current()
        folders = await of_server(client, comfy_settings)
        if layout is not None and folders is None:
            raise ComfyUIError(REMOTE)
        run = cls(client, folders, layout, Path(data_dir) if data_dir is not None and layout is None else None)
        if layout is None:
            await leftovers.sweep(run.data_dir, client)       # what an earlier run could not remove
        for tree in run.trees():
            run._note(leftovers.TREE, tree)
        return run

    # -- what is written down -------------------------------------------------------------------------------------
    def _root_of(self, path: Path) -> Path | None:
        for root in (self.folders.output, self.folders.temp, self.folders.input) if self.folders else ():
            if str(path).startswith(str(root) + os.sep):
                return root
        return None

    def _note(self, kind: str, path: Path) -> None:
        if self.layout is not None:
            manifest.note(self.layout, str(path), manifest.TREE if kind == leftovers.TREE else manifest.MADE)
        elif self.data_dir is not None:
            leftovers.note(self.data_dir, kind, str(self._root_of(path) or path.parent), str(path))

    def _done(self, kind: str, path: Path) -> None:
        if self.layout is None and self.data_dir is not None:
            leftovers.drop(self.data_dir, [(kind, str(self._root_of(path) or path.parent), str(path))])

    # -- the run --------------------------------------------------------------------------------------------------
    def trees(self) -> list[Path]:
        if self.folders is None:
            return []
        return [self.folders.output / self.token, self.folders.temp / self.token, self.folders.input / self.token]

    def place(self, workflow: dict) -> dict:
        """Every save node of the workflow writes into this run's folder (the workflow is changed in place)."""
        for node in workflow.values():
            inputs = node.get("inputs") if isinstance(node, dict) else None
            prefix = inputs.get("filename_prefix") if isinstance(inputs, dict) else None
            if isinstance(prefix, str):
                inputs["filename_prefix"] = f"{self.token}/{prefix.lstrip('/')}"
        return workflow

    async def upload(self, path: Path) -> str:
        return await self.client.upload_image(path, subfolder=self.token)

    def produced(self, prompt_id: str, refs: list[dict]) -> None:
        self.prompt_id, self.refs = prompt_id, list(refs)

    def queued(self, prompt_id: str) -> None:
        self.prompt_id = prompt_id

    async def finish(self) -> list[str]:
        """Removes what ComfyUI kept of this run (module docstring, 3-4); the paths still there."""
        if self.folders is None:
            logger.info("ComfyUI runs on another computer: its copies of this run stay in its folders (%s)", self.token)
        files = [path for path in map(self._file_of, self.refs) if path is not None]
        if files and not any(os.path.lexists(path) for path in files):      # its folders are not where we look
            self._tell(f"ComfyUI's files of this run were not found in {self.folders.output.parent}: its copies may "
                       "be left in its own folders (comfyui.root_dir names another ComfyUI). Tell the person.")
        kept = [str(path) for path in files if not self._remove_file(path)]
        for tree in self.trees():
            if _remove_tree(tree):
                self._done(leftovers.TREE, tree)
            else:
                kept.append(str(tree))
        forgotten = await self.client.forget_prompt(self.prompt_id) if self.prompt_id else True
        if not forgotten and self.layout is None and self.data_dir is not None:
            leftovers.note(self.data_dir, leftovers.PROMPT, str(getattr(self.client, "base_url", "")), self.prompt_id)
        if kept:
            later = "when this temporary chat is deleted" if self.layout is not None else "by the next sweep"
            self._tell(f"ComfyUI kept copies that could not be removed now ({', '.join(kept)}); they are removed "
                       f"{later}. Tell the person.")
        if not forgotten:
            self._tell("ComfyUI did not confirm that this prompt left its history; it goes when ComfyUI restarts.")
        return kept

    def _tell(self, text: str) -> None:
        """A temporary chat's note for the tool's result; an ordinary chat's run logs it (the sweep tries again)."""
        if self.layout is not None:
            temporary_scope.tell(text)
        else:
            logger.warning("ComfyUI run %s: %s", self.token, text.replace(" Tell the person.", ""))

    def _file_of(self, ref: dict) -> Path | None:
        """The file a reference of the prompt's history names, when it is inside its ComfyUI folder."""
        folder = self.folders.of_type(ref.get("type", "output")) if self.folders is not None else None
        name = str(ref.get("filename") or "")
        if folder is None or not name:
            return None
        path = Path(os.path.normpath(folder / str(ref.get("subfolder") or "") / name))
        return path if str(path).startswith(str(folder) + os.sep) else None

    def _remove_file(self, path: Path) -> bool:
        if any(str(path).startswith(str(tree) + os.sep) for tree in self.trees()):
            return True                                      # removed with its run's folder
        self._note(leftovers.MADE, path)                    # a preview outside the run's folder: written down first
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.info("ComfyUI file of a run not removed now (%s)", type(exc).__name__)
        gone = not os.path.lexists(path)
        if gone:
            self._done(leftovers.MADE, path)
        return gone


def _remove_tree(tree: Path) -> bool:
    if not os.path.lexists(tree):
        return True
    if tree.is_symlink() or not manifest.TREE_NAME.match(tree.name):
        return False
    shutil.rmtree(tree, ignore_errors=True)
    return not os.path.lexists(tree)


__all__ = ["REMOTE", "ComfyRun"]
