"""
Client for the ComfyUI HTTP API.

Flow of a generation:
  1. (optional) upload a starting image           -> POST /upload/image
  2. queue the workflow                           -> POST /prompt
  3. wait for completion                          -> GET  /history/<prompt_id>
     (with real progress from WebSocket events    -> /ws, see progress_tracker.py)
  4. download the produced files                  -> GET  /view
  5. (optional) free the VRAM                     -> POST /free
  6. its prompt forgotten, its files removed      -> POST /queue, /history {"delete": [...]} (run_folders.py)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from engine.integrations.comfyui.progress_tracker import ProgressTracker
from engine.core.i18n import msg
from engine.core.platform.http_client import make_client

logger = logging.getLogger(__name__)

POLL_INTERVAL_S = 1.5
FALLBACK_STATUS_INTERVAL_S = 20
SERVER_GONE_S = 60                  # nothing listens on ComfyUI's port this long: it ended (killed, crashed,
                                    # out of memory) and the prompt is lost with it (a restart forgets its queue)
OUTPUT_KEYS = ("images", "gifs", "videos", "animated", "audio")


class ComfyUIError(RuntimeError):
    """Error returned by ComfyUI (workflow validation or execution)."""


class WorkflowRejected(ComfyUIError):
    """POST /prompt refused the workflow; `answer` is ComfyUI's raw reply (read by self_heal.py)."""

    def __init__(self, answer: str):
        super().__init__(rejection_message(answer))
        self.answer = answer


def _new_file(folder: Path, name: str):
    """
    (path, open binary handle) of a file created now in folder: name, else name_2, name_3... A file already there (an
    earlier generation with the same name: ComfyUI's counter restarts when its output folder is emptied) is never
    replaced.
    """
    stem, suffix = Path(name).stem, Path(name).suffix
    for number in range(1, 10000):
        candidate = folder / (name if number == 1 else f"{stem}_{number}{suffix}")
        try:
            return candidate, candidate.open("xb")
        except FileExistsError:
            continue
    raise ComfyUIError(f"No free file name for {name!r} in {folder}")


MODEL_INPUTS = ("ckpt_name", "unet_name", "clip_name", "clip_name1", "clip_name2", "vae_name", "lora_name",
                "model_name", "upscale_model_name", "control_net_name")


def rejection_message(text: str) -> str:
    """
    ComfyUI's refusal of a workflow (POST /prompt) in plain words: a model file the workflow names that is not in
    ComfyUI's models folders, a node type that is not installed (a custom node missing), else ComfyUI's own text. The
    raw answer always follows, cut, so nothing is hidden.
    """
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    found: list[str] = []
    if isinstance(data, dict):
        error = data.get("error") if isinstance(data.get("error"), dict) else {}
        message = str(error.get("message") or "")
        if error.get("type") == "missing_node_type" or "does not exist" in message or "not found" in message.lower():
            found.append(f"a node of the workflow is not installed in ComfyUI ({message.strip()})")
        for node_id, node in (data.get("node_errors") or {}).items():
            node = node if isinstance(node, dict) else {}
            for item in [entry for entry in node.get("errors") or [] if isinstance(entry, dict)]:
                extra = item.get("extra_info") if isinstance(item.get("extra_info"), dict) else {}
                name = str(extra.get("input_name") or "")
                if item.get("type") == "value_not_in_list" and name in MODEL_INPUTS:
                    found.append(f"model file missing in ComfyUI: {extra.get('received_value')!s} ({name} of node "
                                 f"{node_id} {node.get('class_type', '')})".replace(" )", ")"))
    head = "; ".join(dict.fromkeys(found))
    return f"Workflow rejected: {head}. ComfyUI said: {text[:1200]}" if head else f"Workflow rejected: {text[:1500]}"


class ComfyUIClient:
    def __init__(self, base_url: str):
        self._base_url = base_url.rstrip("/")
        self._client_id = uuid.uuid4().hex

    @property
    def base_url(self) -> str:
        return self._base_url

    async def upload_image(self, path: Path, subfolder: str = "") -> str:
        """
        Uploads an image to the input folder of ComfyUI and returns the name its LoadImage nodes take. `subfolder`
        (the run's own folder, run_folders.py): the file goes to input/<subfolder>/, named "subfolder/name".
        """
        form = {"overwrite": "true", "subfolder": subfolder} if subfolder else {"overwrite": "true"}
        async with make_client("local", timeout=120) as client:
            with path.open("rb") as handle:
                response = await client.post(
                    f"{self._base_url}/upload/image",
                    files={"image": (path.name, handle, "application/octet-stream")},
                    data=form,
                )
            response.raise_for_status()
            name = response.json()["name"]
            return f"{subfolder}/{name}" if subfolder else name

    async def server_argv(self) -> list[str] | None:
        """The command line ComfyUI runs with (GET /system_stats), None when it does not say."""
        try:
            async with make_client("local", timeout=10) as client:
                response = await client.get(f"{self._base_url}/system_stats")
            argv = response.json().get("system", {}).get("argv") if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return [str(part) for part in argv] if isinstance(argv, list) else None

    async def forget_prompt(self, prompt_id: str) -> bool:
        """Removes a prompt from ComfyUI's queue and history (its text and file names): True when both answered."""
        answered = True
        try:
            async with make_client("local", timeout=30) as client:
                for route in ("queue", "history"):
                    response = await client.post(f"{self._base_url}/{route}", json={"delete": [prompt_id]})
                    answered = answered and response.status_code == 200
        except httpx.HTTPError:
            return False
        return answered

    async def queue_workflow(self, workflow: dict[str, Any]) -> str:
        async with make_client("local", timeout=60) as client:
            response = await client.post(f"{self._base_url}/prompt", json={"prompt": workflow, "client_id": self._client_id})
        if response.status_code != 200:
            raise WorkflowRejected(response.text)
        return response.json()["prompt_id"]

    async def wait_for_outputs(self, prompt_id: str, timeout_s: float, on_progress=None,
                               node_types: dict[str, str] | None = None, ended=None) -> list[dict[str, Any]]:
        """
        Waits for the end of the execution and returns the list of produced files.
        Real progress (steps, time left) comes from the WebSocket events;
        completion is checked by polling /history (it works even without WebSocket).
        A ComfyUI that stopped (its port refuses connections) fails the wait at once when `ended()` says the process
        CarlEgid started has exited, else after SERVER_GONE_S: never a wait until timeout_s for a prompt that is gone.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_s
        started = loop.time()
        refused_since: float | None = None
        tracker = ProgressTracker(self._base_url, self._client_id, prompt_id, node_types or {}, on_progress) if on_progress else None
        tracker_task = asyncio.create_task(tracker.run()) if tracker else None
        try:
            async with make_client("local", timeout=30) as client:
                while loop.time() < deadline:
                    try:
                        response = await client.get(f"{self._base_url}/history/{prompt_id}")
                        refused_since = None
                        entry = response.json().get(prompt_id) if response.status_code == 200 else None
                    except httpx.ConnectError as exc:
                        refused_since = loop.time() if refused_since is None else refused_since
                        if (ended is not None and ended()) or loop.time() - refused_since >= SERVER_GONE_S:
                            raise ComfyUIError("ComfyUI stopped during the generation (its process ended or it no "
                                               "longer answers): this step was lost and must be generated again") from exc
                        entry = None
                    except (httpx.TransportError, ValueError) as exc:
                        # ComfyUI busy on the GPU (slow answer) or restarting its socket: the generation goes on,
                        # polled again until the deadline instead of being reported as failed
                        logger.debug("ComfyUI history not read (%s): polled again", exc)
                        entry = None
                    if entry:
                        status = entry.get("status", {})
                        if status.get("status_str") == "error":
                            raise ComfyUIError(self._error_message(status))
                        if status.get("completed", True):
                            return self._collect_outputs(entry.get("outputs", {}))
                    # If the WebSocket has been silent for a while we show at least the elapsed time
                    if tracker and time.monotonic() - tracker.last_update > FALLBACK_STATUS_INTERVAL_S:
                        await on_progress(msg("Generation in progress... {seconds} s", seconds=int(loop.time() - started)))
                        tracker.last_update = time.monotonic()
                    await asyncio.sleep(POLL_INTERVAL_S)
        finally:
            if tracker_task:
                tracker_task.cancel()
                await asyncio.gather(tracker_task, return_exceptions=True)
        raise ComfyUIError(f"Generation not completed within {timeout_s:.0f}s")

    async def download_output(self, file_ref: dict[str, Any], target_dir: Path) -> Path:
        params = {"filename": file_ref["filename"], "subfolder": file_ref.get("subfolder", ""), "type": file_ref.get("type", "output")}
        target_dir.mkdir(parents=True, exist_ok=True)
        # The name comes from the ComfyUI server: only its last component, never a path out of target_dir
        name = Path(str(file_ref["filename"]).replace("\\", "/")).name
        if name in ("", ".", ".."):
            raise ComfyUIError(f"Invalid output file name: {file_ref['filename']!r}")
        async with make_client("local", timeout=300) as client:
            async with client.stream("GET", f"{self._base_url}/view", params=params) as response:
                response.raise_for_status()
                target, handle = _new_file(target_dir, name)
                try:
                    with handle:
                        async for chunk in response.aiter_bytes():       # a video is not held in memory
                            handle.write(chunk)
                except BaseException:
                    target.unlink(missing_ok=True)                       # only the file created just above
                    raise
        return target

    async def free_memory(self) -> None:
        """Unloads the ComfyUI models from the GPU."""
        try:
            async with make_client("local", timeout=30) as client:
                await client.post(f"{self._base_url}/free", json={"unload_models": True, "free_memory": True})
        except httpx.HTTPError as exc:
            logger.warning("Could not free the ComfyUI memory: %s", exc)

    # ------------------------------------------------------------------ #
    # Utility
    # ------------------------------------------------------------------ #

    @staticmethod
    def _collect_outputs(outputs: dict[str, Any]) -> list[dict[str, Any]]:
        files = []
        for node_output in outputs.values():
            for key in OUTPUT_KEYS:
                files += [f for f in node_output.get(key, []) if isinstance(f, dict) and f.get("filename")]
        return files

    @staticmethod
    def _error_message(status: dict[str, Any]) -> str:
        for kind, data in status.get("messages", []):
            if kind == "execution_error":
                return f"{data.get('node_type')}: {data.get('exception_message', '').strip()}"
            if kind == "execution_interrupted":          # cancelled in ComfyUI (its Cancel, /interrupt) mid-run
                node = (data or {}).get("node_type")
                return "the run was interrupted in ComfyUI" + (f" at the node {node}" if node else "")
        return "execution error in ComfyUI"
