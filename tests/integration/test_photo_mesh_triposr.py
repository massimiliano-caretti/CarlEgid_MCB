"""
TripoSR for real (TODO_LIST OBJ-3): a drawn object (no person, tests/support/synthetic_faces.py) through create_3d_model's
photo route with the real services, the real likeness guard, the real helper in the "carlegid_media" environment and
the task sandbox (network off, the GPU visible). The shared Ollama is NOT asked to unload its models (a stand-in
unload): the test never touches what other programs hold, and refuses itself when the GPU has too little room.

Slow (about 15-25 s of GPU) and skipped unless run with --run-slow, and where the model folder
(~/00_MODELLI_LLM/TripoSR or paths.models_dir/TripoSR), the environment, bubblewrap or a free NVIDIA GPU is missing.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.storage import ai_mark_3d
from engine.tools.media import photo_mesh
from engine.tools.media.model3d import Create3DModelTool
from tests.support import synthetic_faces as synthetic

MODELS = Path.home() / "00_MODELLI_LLM"
PYTHON = Path(photo_mesh.DEFAULT_PYTHON).expanduser()


def _free_mb() -> int:
    try:
        done = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=10)
        return int(done.stdout.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0


pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not all((MODELS / photo_mesh.MODEL_FOLDER / name).is_file() for name in photo_mesh.MODEL_FILES)
                       or not PYTHON.exists() or shutil.which("bwrap") is None,
                       reason="TripoSR, the carlegid_media environment or bubblewrap is missing"),
]


def test_a_drawn_object_becomes_a_marked_mesh_on_the_gpu(services, monkeypatch):
    if _free_mb() < photo_mesh.MIN_FREE_MB:
        pytest.skip("the GPU is busy or absent")
    from engine.tools.framework.base import ToolContext

    async def no_unload():
        return None
    monkeypatch.setattr(services.ollama, "unload_all", no_unload)
    services.settings.paths.models_dir = MODELS
    services.settings.model3d.photo_to_3d = True

    async def emit(event):
        pass
    context = ToolContext(conversation_id="photo-mesh-live", model_name="m", services=services, emit=emit,
                          interactive=False)
    photo = synthetic.save(synthetic.objects()["mug"], context.workspace, "mug.png")
    result = asyncio.run(Create3DModelTool().run({"photo": str(photo)}, context))
    assert result.ok, result.output
    glb = next(path for path in result.files if path.suffix == ".glb")
    assert ai_mark_3d.route_of(glb.read_bytes(), ".glb") == "photo"
    found = result.structured["triposr"]
    assert found["triangles"] > 1000 and found["device"] == "cuda"
    assert 0 < found["peak_vram_mb"]["reserved"] < photo_mesh.MIN_FREE_MB
