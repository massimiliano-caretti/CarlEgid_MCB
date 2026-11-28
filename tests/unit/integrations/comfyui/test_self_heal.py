"""
A model folder deleted under a running ComfyUI (live 2026-11-25: every loader refused with a FileNotFoundError until
the folders were recreated by hand): CarlEgid's own ComfyUI is restarted once and the prompt submitted once more, a
ComfyUI someone else started is never touched, at most one restart a minute, other refusals are not retried, and a
model folder CarlEgid moves to the Trash stops its own ComfyUI first.

The ComfyUI here is tests/support/fake_comfyui_server.py, run as a real child process by the real server manager.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import ComfyUISettings
from engine.integrations.comfyui import self_heal, server_manager
from engine.integrations.comfyui.comfyui_client import ComfyUIClient, ComfyUIError
from engine.integrations.comfyui.model_roots import model_roots, touches_models
from engine.integrations.comfyui.server_manager import ComfyUIServerManager
from engine.storage import trash as trash_module
from engine.storage.trash import Trash

FAKE = Path(__file__).resolve().parents[3] / "support" / "fake_comfyui_server.py"
WORKFLOW = {"1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "model.gguf"}}}

STALE = {   # the real answer of 2026-11-25 (ComfyUI's execution.py), paths shortened
    "error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation",
              "details": "Exception when validating inner node: [Errno 2] No such file or directory: "
                         "'/models/FLUX/split_files/diffusion_models'", "extra_info": {}},
    "node_errors": {"12": {"errors": [{
        "type": "exception_during_inner_validation", "message": "Exception when validating inner node",
        "details": "[Errno 2] No such file or directory: '/models/FLUX/split_files/diffusion_models'",
        "extra_info": {"input_name": "model", "exception_type": "FileNotFoundError",
                       "exception_message": "[Errno 2] No such file or directory: "
                                            "'/models/FLUX/split_files/diffusion_models'"}}],
        "dependent_outputs": ["9"], "class_type": "UnetLoaderGGUF"}}}
MISSING_FILE = {
    "error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation",
              "details": "", "extra_info": {}},
    "node_errors": {"4": {"errors": [{"type": "value_not_in_list", "message": "Value not in list",
                                      "details": "unet_name: 'model.gguf' not in []",
                                      "extra_info": {"input_name": "unet_name", "received_value": "model.gguf"}}],
                          "dependent_outputs": ["9"], "class_type": "UnetLoaderGGUF"}}}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Comfy:
    """A fake ComfyUI folder, its server manager and the services the generation path reads."""

    def __init__(self, tmp_path: Path, refuse_starts: list[int], refusal: dict = STALE, busy: bool = False):
        self.root = tmp_path / "ComfyUI"
        (self.root / "models" / "unet").mkdir(parents=True)
        shutil.copy(FAKE, self.root / "main.py")
        (self.root / "scenario.json").write_text(json.dumps({"refuse_starts": refuse_starts, "refusal": refusal}))
        self.settings = ComfyUISettings(base_url=f"http://127.0.0.1:{_free_port()}", root_dir=self.root,
                                        python_executable=Path(sys.executable), startup_timeout_s=30)
        self.manager = ComfyUIServerManager(self.settings, tmp_path / "data" / "comfyui.log")
        self.statuses: list[str] = []
        self.services = SimpleNamespace(
            comfy=ComfyUIClient(self.settings.base_url), comfy_server=self.manager,
            settings=SimpleNamespace(comfyui=self.settings, paths=SimpleNamespace(data_dir=tmp_path / "data"),
                                     safety=None),
            ollama=SimpleNamespace(gpu=SimpleNamespace(generation_busy=busy)))

    async def status(self, text: str) -> None:
        self.statuses.append(str(text))

    async def queue(self) -> str:
        return await self_heal.queue_with_recovery(self.services, dict(WORKFLOW), self.status)

    def starts(self) -> int:
        counter = self.root / "starts.txt"
        return int(counter.read_text()) if counter.exists() else 0

    def prompts(self) -> list[int]:
        log = self.root / "prompts.log"
        return [int(line) for line in log.read_text().split()] if log.exists() else []


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch):
    """The manager polls ComfyUI every 2 s while it starts: 0.05 s here (the same code otherwise)."""
    async def sleep(seconds):
        await asyncio.sleep(min(seconds, 0.05))
    monkeypatch.setattr(server_manager, "asyncio", SimpleNamespace(Lock=asyncio.Lock, sleep=sleep,
                                                                   get_running_loop=asyncio.get_running_loop))


@pytest.fixture
def comfies():
    made: list[Comfy] = []
    yield made
    for comfy in made:
        comfy.manager.stop_and_wait(5)


async def started_by_someone_else(comfy: Comfy) -> subprocess.Popen:
    """The fake ComfyUI started by the test itself (the owner's own), once it answers."""
    port = comfy.settings.base_url.rsplit(":", 1)[1]
    other = subprocess.Popen([sys.executable, "main.py", "--port", port], cwd=comfy.root)
    deadline = time.monotonic() + 20
    while not await comfy.manager.is_running() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    return other


def own(tmp_path, comfies, *args, **kwargs) -> Comfy:
    comfy = Comfy(tmp_path, *args, **kwargs)
    comfies.append(comfy)
    return comfy


# --------------------------------------------------------------------------- #
# The refusal over a deleted model folder
# --------------------------------------------------------------------------- #

def test_the_refusal_over_a_deleted_folder_is_told_apart_from_other_refusals():
    assert self_heal.stale_model_folders(json.dumps(STALE))
    assert not self_heal.stale_model_folders(json.dumps(MISSING_FILE))       # a missing FILE: restarting cannot help
    image = {"error": {"type": "prompt_outputs_failed_validation"},
             "node_errors": {"3": {"class_type": "LoadImage", "errors": [{
                 "type": "custom_validation_failed", "details": "[Errno 2] No such file or directory: 'in.png'"}]}}}
    assert not self_heal.stale_model_folders(json.dumps(image))              # an input image, not a model folder
    assert not self_heal.stale_model_folders(json.dumps({**STALE, "error": {**STALE["error"], "type": "other"}}))
    assert not self_heal.stale_model_folders("Internal Server Error")


@pytest.mark.asyncio
async def test_one_restart_and_one_retry_then_the_prompt_runs(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[1])
    await comfy.manager.ensure_running()
    first_pid = comfy.manager._process.pid

    assert await comfy.queue() == "prompt-2"
    assert comfy.starts() == 2 and comfy.prompts() == [1, 2]                 # exactly one restart, one retry
    assert comfy.manager._process.pid != first_pid and comfy.manager.started_here()
    assert any("restarting ComfyUI" in line for line in comfy.statuses)


@pytest.mark.asyncio
async def test_a_retry_refused_too_returns_the_first_refusal_explained(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[1, 2, 3])
    await comfy.manager.ensure_running()

    with pytest.raises(ComfyUIError) as error:
        await comfy.queue()
    assert str(error.value).startswith("Workflow rejected:") and "still refuses the prompt" in str(error.value)
    assert comfy.starts() == 2 and comfy.prompts() == [1, 2]                 # no loop
    assert "still refuses the prompt" in comfy.statuses[-1]


@pytest.mark.asyncio
async def test_a_comfyui_carlegid_did_not_start_is_never_restarted(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[1])
    other = await started_by_someone_else(comfy)
    try:
        await comfy.manager.ensure_running()                                 # already answering: not started here
        assert not comfy.manager.started_here()
        with pytest.raises(ComfyUIError) as error:
            await comfy.queue()
        assert "CarlEgid did not start this ComfyUI" in str(error.value)
        assert other.poll() is None and comfy.starts() == 1 and comfy.prompts() == [1]
    finally:
        other.terminate()
        other.wait(5)


@pytest.mark.asyncio
async def test_at_most_one_restart_a_minute(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[1, 2, 3])
    await comfy.manager.ensure_running()
    with pytest.raises(ComfyUIError):
        await comfy.queue()                                                  # restart 1 -> start 2, still refused
    with pytest.raises(ComfyUIError) as error:
        await comfy.queue()                                                  # within the minute: no restart
    assert "less than a minute ago" in str(error.value)
    assert comfy.starts() == 2 and comfy.prompts() == [1, 2, 2]

    self_heal._STATES[comfy.manager].last_restart -= self_heal.RESTART_EVERY_S + 1
    with pytest.raises(ComfyUIError):
        await comfy.queue()                                                  # a minute later: one more restart
    assert comfy.starts() == 3 and comfy.prompts() == [1, 2, 2, 2, 3]


@pytest.mark.asyncio
async def test_other_refusals_are_not_retried(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[1], refusal=MISSING_FILE)
    await comfy.manager.ensure_running()
    with pytest.raises(ComfyUIError) as error:
        await comfy.queue()
    assert "model file missing in ComfyUI: model.gguf" in str(error.value)
    assert comfy.starts() == 1 and comfy.prompts() == [1] and comfy.statuses == []


# --------------------------------------------------------------------------- #
# Model folders leaving through the Trash
# --------------------------------------------------------------------------- #

def test_the_model_roots_are_comfyuis_folder_and_its_extra_paths(tmp_path):
    root = tmp_path / "ComfyUI"
    root.mkdir()
    (root / "extra_model_paths.yaml").write_text(
        "flux:\n    base_path: /models/FLUX/split_files\n    diffusion_models: diffusion_models\n"
        "    vae: |\n        vae\n        vae_extra\n    is_default: true\nbroken: 3\n")
    (tmp_path / "more.yaml").write_text("wan:\n    base_path: wan\n    unet: .\n")
    settings = ComfyUISettings(root_dir=root, extra_args=["--lowvram", "--extra-model-paths-config",
                                                          str(tmp_path / "more.yaml")])
    roots = model_roots(settings)
    assert roots == [root / "models", Path("/models/FLUX/split_files/diffusion_models"),
                     Path("/models/FLUX/split_files/vae"), Path("/models/FLUX/split_files/vae_extra"),
                     tmp_path / "wan"]
    assert touches_models("/models/FLUX", roots)                             # holds a model folder
    assert touches_models(root / "models" / "unet" / "old", roots)          # lies in one
    assert not touches_models(tmp_path / "Documents", roots)


@pytest.mark.asyncio
async def test_a_model_folder_sent_to_the_trash_stops_carlegids_comfyui_first(tmp_path, comfies, monkeypatch):
    monkeypatch.setattr(trash_module, "_KEEP_HOOKS", [])
    trash_module.add_keep_hook(self_heal.before_trash)
    comfy = own(tmp_path, comfies, refuse_starts=[])
    await comfy.manager.ensure_running()
    process = comfy.manager._process

    unrelated = tmp_path / "notes"
    unrelated.mkdir()
    assert Trash.for_services(comfy.services).keep(unrelated) is not None
    assert process.poll() is None                                            # not a model folder: left running

    assert Trash.for_services(comfy.services).keep(comfy.root / "models" / "unet") is not None
    assert process.poll() is not None and not comfy.manager.started_here()  # stopped before the move
    assert await comfy.queue() == "prompt-2" and comfy.starts() == 2       # started again on next use


@pytest.mark.asyncio
async def test_during_a_generation_the_trash_restarts_comfyui_after_it(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[], busy=True)
    await comfy.manager.ensure_running()
    process = comfy.manager._process

    assert self_heal.release_model_path(comfy.services, comfy.root / "models")
    assert process.poll() is None                                            # the generation in progress goes on
    assert await comfy.queue() == "prompt-2" and comfy.starts() == 2       # the next prompt gets a fresh ComfyUI
    assert process.poll() is not None


@pytest.mark.asyncio
async def test_the_trash_never_stops_a_comfyui_carlegid_did_not_start(tmp_path, comfies):
    comfy = own(tmp_path, comfies, refuse_starts=[])
    other = await started_by_someone_else(comfy)
    try:
        assert not self_heal.release_model_path(comfy.services, comfy.root / "models")
        assert other.poll() is None
    finally:
        other.terminate()
        other.wait(5)
