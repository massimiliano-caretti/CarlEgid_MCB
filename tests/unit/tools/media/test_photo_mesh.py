"""
create_3d_model with a photo: TripoSR (engine/tools/media/photo_mesh.py, TODO_LIST OBJ-3) behind model3d.photo_to_3d,
with the real services and a stand-in for the helper's program (it writes the GLB the helper would write, with the
helper's own GLB writer); the real run is tests/integration/test_photo_mesh_triposr.py.

  - off: refused with the switch's reason, nothing runs; a photo-only call passes the strict argument check;
  - what is missing (the environment, a model file), a photo outside the chat's folder: said, nothing starts;
  - the GPU busy (a generation running or waiting, a background job's lease, too little free VRAM once the language
    models are out): refused with the reason, nothing preempted, the program never starts;
  - a run: the GLB and its preview, both marked with the route "photo", the strongest notice, the card's route, the
    measures (vertices, seconds, peak VRAM), the "not plain" background said; a failed program leaves no GLB;
  - the helper: the object found on a plain border, a busy border reported, its GLB read back by the engine, the
    surface turned outwards; the engine never imports torch for it.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import face_detection as fd
from engine.storage import ai_mark_3d
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.media import photo_mesh
from engine.tools.media.model3d import Create3DModelTool
from tests.support import synthetic_faces as synthetic

ROOT = Path(__file__).resolve().parents[4]
HELPER = ROOT / "engine" / "sandbox" / "helpers" / "triposr_mesh.py"


def _helper():
    spec = importlib.util.spec_from_file_location("triposr_mesh_under_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeGpu:
    def __init__(self, busy=0, holders=()):
        self.busy, self.holders, self.exclusive_used = busy, list(holders), 0

    @property
    def generation_busy(self):
        return self.busy > 0

    @property
    def queued_generations(self):
        return self.busy

    @property
    def background_holders(self):
        return self.holders


class Session:
    def __init__(self, services, tmp_path, monkeypatch, on=True, free_mb=7000, runner=None):
        from engine.tools.framework.base import ToolContext

        np = pytest.importorskip("numpy")
        self.np = np
        settings = services.settings
        models = tmp_path / "models"
        for name in photo_mesh.MODEL_FILES:
            (models / "TripoSR" / name).parent.mkdir(parents=True, exist_ok=True)
            (models / "TripoSR" / name).write_text("x")
        python = tmp_path / "media" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("")
        settings.paths.models_dir = models
        settings.model3d.photo_to_3d, settings.model3d.photo_python = on, str(python)
        self.gpu = FakeGpu()
        real_busy = photo_mesh.gpu_busy
        monkeypatch.setattr(photo_mesh, "gpu_busy", lambda services: real_busy(
            SimpleNamespace(ollama=SimpleNamespace(gpu=self.gpu))))
        monkeypatch.setattr(fd, "check", lambda photo, model: fd.FaceCheck(fd.NONE, views=4))
        self.commands = []

        async def free():
            return "" if free_mb >= photo_mesh.MIN_FREE_MB else f"the GPU is busy: only {free_mb} MiB free"
        monkeypatch.setattr(photo_mesh, "_free_vram", free)

        class Exclusive:
            async def __aenter__(inner):
                self.gpu.exclusive_used += 1

            async def __aexit__(inner, *exc):
                return False
        from engine.tools.media import generation
        monkeypatch.setattr(generation, "exclusive_gpu", lambda context, free_llm=True: Exclusive())
        monkeypatch.setattr(photo_mesh, "_runner", lambda context, readable, writable, timeout: runner or self.run)
        self.context = ToolContext(conversation_id="photo-mesh", model_name="m", services=services,
                                   emit=self.emit, interactive=True)
        self.photo = synthetic.save(synthetic.objects()["mug"], self.context.workspace, "mug.png")

    async def emit(self, event):
        pass

    def run(self, command):
        self.commands.append(command)
        target = Path(command[3])
        vertices = self.np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=self.np.float32)
        faces = self.np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=self.np.uint32)
        _helper().write_glb(str(target), vertices, faces, self.np.full((4, 3), 0.5, dtype=self.np.float32))
        result = {"ok": True, "file": str(target), "vertices": 4, "triangles": 4, "background": "not plain",
                  "seconds": {"total": 14.7}, "peak_vram_mb": {"allocated": 1847, "reserved": 2004}}
        return subprocess.CompletedProcess(command, 0, "@@RESULT " + json.dumps(result) + "\n", "")

    def call(self, **arguments):
        arguments.setdefault("photo", str(self.photo))
        return asyncio.run(Create3DModelTool().run(arguments, self.context))


def test_off_is_refused_with_the_reason_and_nothing_runs(services, tmp_path, monkeypatch):
    session = Session(services, tmp_path, monkeypatch, on=False)
    result = session.call()
    assert not result.ok and "switched off" in result.output and "model3d.photo_to_3d" in result.output
    assert session.commands == [] and session.gpu.exclusive_used == 0


def test_a_photo_only_call_passes_the_strict_check_and_the_schema_is_unchanged():
    tool = Create3DModelTool()
    check = tool_argument_check(tool, {"photo": "mug.png"}, strict=True)
    assert not check.violations and check.arguments["scene"] == {"name": "mug"}
    assert "photo" not in json.dumps(tool.schema())                 # no schema growth without the owner's OK
    assert tool_argument_check(tool, {"scene": {"parts": []}}, strict=True).arguments == {"scene": {"parts": []}}


def test_what_is_missing_and_a_photo_outside_the_chat_are_said(services, tmp_path, monkeypatch):
    session = Session(services, tmp_path, monkeypatch)
    (tmp_path / "models" / "TripoSR" / "model.ckpt").unlink()
    result = session.call()
    assert not result.ok and "model.ckpt" in result.output and "never" in result.output
    outside = synthetic.save(synthetic.objects()["cube"], tmp_path, "outside.png")
    result = session.call(photo=str(outside))
    assert not result.ok and "outside this chat's folder" in result.output
    result = session.call(photo=str(session.context.workspace / "missing.png"))
    assert not result.ok and "not found" in result.output
    assert session.commands == []


@pytest.mark.parametrize("busy, holders, free_mb, reason", [
    (1, (), 7000, "1 generation(s) running or waiting"),
    (0, ("fine-tuning",), 7000, "held by a background job (fine-tuning)"),
    (0, (), 1200, "only 1200 MiB free"),
])
def test_a_busy_gpu_is_refused_with_the_reason(services, tmp_path, monkeypatch, busy, holders, free_mb, reason):
    session = Session(services, tmp_path, monkeypatch, free_mb=free_mb)
    session.gpu.busy, session.gpu.holders = busy, list(holders)
    result = session.call()
    assert not result.ok and reason in result.output and "GPU" in result.output
    assert session.commands == []
    assert not list(session.context.workspace.glob("outputs/*.glb"))


def test_a_run_delivers_a_marked_mesh_with_its_measures(services, tmp_path, monkeypatch):
    session = Session(services, tmp_path, monkeypatch)
    services.settings.media.ai_mark = False                       # the photo route is marked anyway
    result = session.call()
    assert result.ok, result.output
    glb = next(path for path in result.files if path.suffix == ".glb")
    preview = next(path for path in result.files if path.suffix == ".png")
    assert ai_mark_3d.route_of(glb.read_bytes(), ".glb") == "photo"
    assert b"DigitalSourceType" in preview.read_bytes()
    assert "4 vertices" in result.output and "peak GPU memory 2004 MiB" in result.output
    assert "background is not plain" in result.output and "invent" in result.output.lower()
    assert result.structured["route"] == "photo" and result.structured["triposr"]["triangles"] == 4
    command = session.commands[0]
    assert command[1] == str(photo_mesh.HELPER) and command[-1] == "cuda" and command[-2] == "256"
    assert session.gpu.exclusive_used == 1
    card = (result.cards or [None])[0] or result.preview
    assert card["route"] == "photo"
    again = session.call()                                          # a second photo never replaces the first
    assert again.ok and {p.name for p in again.files}.isdisjoint({p.name for p in result.files})


def test_a_failed_program_leaves_no_mesh(services, tmp_path, monkeypatch):
    def broken(command):
        Path(command[3]).write_bytes(b"half")
        return subprocess.CompletedProcess(command, 1, '@@RESULT {"ok": false, "error": "CUDA out of memory"}\n', "")
    session = Session(services, tmp_path, monkeypatch, runner=broken)
    result = session.call()
    assert not result.ok and "CUDA out of memory" in result.output
    assert not list((session.context.workspace / "outputs").glob("*.glb"))


def test_the_helper_finds_the_object_and_reports_a_busy_background(tmp_path):
    np = pytest.importorskip("numpy")
    helper = _helper()
    image, how = helper.prepare(str(synthetic.save(synthetic.objects()["mug"], tmp_path, "mug.png")))
    assert how == "plain" and image.shape[0] == image.shape[1] and image.shape[2] == 3
    assert abs(float(image[0, 0, 0]) - 0.5) < 1e-6                 # the background set on grey
    _, how = helper.prepare(str(synthetic.save(synthetic.objects()["noise"], tmp_path, "noise.png")))
    assert how == "not plain"
    from PIL import Image
    Image.new("RGB", (200, 200), (240, 240, 240)).save(tmp_path / "empty.png")
    with pytest.raises(ValueError, match="no object"):
        helper.prepare(str(tmp_path / "empty.png"))
    assert np is not None


def test_the_helpers_glb_reads_back_and_its_surface_faces_outwards(tmp_path):
    np = pytest.importorskip("numpy")
    from engine.formats.mesh3d.readers import read_model

    helper = _helper()
    vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=np.float32)
    faces = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], dtype=np.uint32)
    helper.write_glb(str(tmp_path / "t.glb"), vertices, faces, np.full((4, 3), 0.25, dtype=np.float32))
    model = read_model(tmp_path / "t.glb")
    assert len(model.triangles()) == 4 and model.parts[0].name == "reconstruction"
    pytest.importorskip("skimage")
    axis = np.linspace(-1, 1, 40)
    x, y, z = np.meshgrid(axis, axis, axis, indexing="ij")
    density = 50.0 * np.exp(-(x ** 2 + y ** 2 + z ** 2) * 4)       # a ball: dense inside
    found, triangles = helper.surface(density, 1.0)
    a, b, c = (found[triangles[:, k]] for k in range(3))
    assert float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) > 0


def test_the_engine_never_imports_torch_for_it():
    code = ("import sys; import engine.tools.media.photo_mesh, engine.tools.media.model3d; "
            "print('torch' in sys.modules, 'skimage' in sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, timeout=120)
    assert done.stdout.strip() == "False False", done.stderr[-400:]
