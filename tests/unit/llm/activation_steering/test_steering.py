"""
Optional directional steering backend (engine/llm/activation_steering).

The engine side is torch-free and tested here directly. The torch side (loader, hook maths,
zero vector = identical logits, per-token scales, builder, worker protocol) lives in
tests/support/fakes/steering_torch_checks.py with tiny random models on the CPU: run directly when torch is
importable, otherwise in a subprocess with the worker's Python, skipped if there is none.
Nothing is downloaded and nothing is loaded on the GPU.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import struct
import subprocess
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.core.settings import SteeringSettings
from engine.llm.activation_steering import directions as dirfiles
from engine.llm.activation_steering.backend import (SteeredModel, SteeringBackend, find_worker_python, model_name, plain_name,
                                                    steered_name)
from engine.llm.activation_steering.chat_format import OutputSplitter, to_template_messages
from engine.llm.activation_steering.model_files import ModelFolderError, read_model_folder
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.backends.ollama_client import OllamaClient
from engine.agents.loop.tool_call_repair import parse_text_tool_calls  # what the engine gives the backend

ROOT = Path(__file__).resolve().parents[4]
CHECKS_FILE = ROOT / "tests" / "support" / "fakes" / "steering_torch_checks.py"
HAS_TORCH = importlib.util.find_spec("torch") is not None and importlib.util.find_spec("transformers") is not None


# ---------------------------------------------------------------------------
# Torch side
# ---------------------------------------------------------------------------

def _torch_check_names() -> list[str]:
    source = CHECKS_FILE.read_text(encoding="utf-8")
    return [line.split("(")[0][4:] for line in source.splitlines() if line.startswith("def check_")]


@pytest.mark.skipif(not HAS_TORCH, reason="torch / transformers not installed in this environment")
@pytest.mark.parametrize("name", _torch_check_names())
def test_torch_checks_in_process(name):
    sys.path.insert(0, str(CHECKS_FILE.parent))
    from tests.support.fakes import steering_torch_checks
    getattr(steering_torch_checks, name)()


@pytest.mark.skipif(HAS_TORCH, reason="already run in process")
def test_torch_checks_with_worker_python():
    python = find_worker_python(os.environ.get("CARLEGID_STEERING_PYTHON", ""))
    if not python:
        pytest.skip("no Python environment with torch + transformers found for the steering worker")
    result = subprocess.run([python, str(CHECKS_FILE)], cwd=str(ROOT), capture_output=True, text=True, timeout=600,
                            env={**os.environ, "CUDA_VISIBLE_DEVICES": "", "PYTHONPATH": str(ROOT)})
    assert result.returncode == 0 and "ALL OK" in result.stdout, result.stdout[-4000:] + result.stderr[-2000:]


def test_real_worker_process_on_cpu(tmp_path):
    """The whole lifecycle with the real worker process: start, load from disk, stream, live scale, stop."""
    python = find_worker_python(os.environ.get("CARLEGID_STEERING_PYTHON", ""))
    if not python:
        pytest.skip("no Python environment with torch + transformers found for the steering worker")
    env = {**os.environ, "CUDA_VISIBLE_DEVICES": "", "PYTHONPATH": str(ROOT)}
    folder = tmp_path / "tiny"
    subprocess.run([python, str(CHECKS_FILE), "--save-tiny", str(folder)], cwd=str(ROOT), env=env, check=True,
                   capture_output=True, timeout=300)
    layers, hidden = read_model_folder(folder).n_layers, read_model_folder(folder).hidden
    direction = dirfiles.write_rows(tmp_path / "d.f32", [[1.0] + [0.0] * (hidden - 1)] * layers)
    settings = SteeringSettings(python=python, models=[{"name": "tiny", "path": str(folder), "direction": str(direction),
                                                        "ffn_scale": -1.0, "device": "cpu"}])
    ollama = OllamaClient("http://127.0.0.1:9")
    backend = SteeringBackend(settings, ollama, tmp_path / "data", parse_tool_calls=parse_text_tool_calls)
    ollama.add_backend(backend)
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]

    async def main():
        os.environ["CUDA_VISIBLE_DEVICES"] = ""                       # inherited by the worker: CPU only
        try:
            chunks = [c async for c in ollama.chat_stream("tiny:steered", [{"role": "user", "content": "hi"}],
                                                          tools=tools, think=False,
                                                          options={"temperature": 0, "num_predict": 6})]
            running = backend.status()
            await backend.set_live_scale("tiny:steered", ffn=2.0)
            reply = await ollama.chat("tiny:steered", [{"role": "user", "content": "hi"}],
                                      options={"temperature": 0.7, "top_p": 0.9, "top_k": 20, "num_predict": 4, "seed": 1})
            return chunks, running, reply
        finally:
            await backend.shutdown()

    previous = os.environ.get("CUDA_VISIBLE_DEVICES")
    try:
        chunks, running, reply = asyncio.run(main())
    finally:
        if previous is None:
            os.environ.pop("CUDA_VISIBLE_DEVICES", None)
        else:
            os.environ["CUDA_VISIBLE_DEVICES"] = previous
    assert running["running"] and running["device"] == "cpu"
    final = chunks[-1]
    assert final["done"] and final["prompt_eval_count"] > 0 and 1 <= final["eval_count"] <= 6
    assert reply["role"] == "assistant"
    assert backend.status()["running"] is False


# ---------------------------------------------------------------------------
# Direction files and model folders (torch-free)
# ---------------------------------------------------------------------------

def test_direction_file_validation_and_renormalization(tmp_path):
    path = dirfiles.write_rows(tmp_path / "v.f32", [[3.0, 4.0], [0.0, 0.0], [0.0, 2.0]])
    assert path.stat().st_size == 3 * 2 * 4
    assert dirfiles.read_rows(path, 3, 2) == [[0.6, 0.8], [0.0, 0.0], [0.0, 1.0]]
    with pytest.raises(dirfiles.DirectionFileError, match="another model"):
        dirfiles.check_size(path, 4, 2)                      # like ds4 rejecting a file of the wrong row count
    with pytest.raises(dirfiles.DirectionFileError):
        dirfiles.check_size(tmp_path / "missing.f32", 3, 2)
    (tmp_path / "nan.f32").write_bytes(b"\x00\x00\xc0\x7f" * 2)
    with pytest.raises(dirfiles.DirectionFileError, match="NaN"):
        dirfiles.read_rows(tmp_path / "nan.f32", 1, 2)


def write_safetensors(path: Path, tensors: dict[str, tuple[str, list[int], bytes]]) -> Path:
    """A .safetensors file written by hand: {name: (dtype, shape, raw little-endian bytes)}."""
    header, data = {"__metadata__": {"format": "pt"}}, b""
    for name, (dtype, shape, raw) in tensors.items():
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [len(data), len(data) + len(raw)]}
        data += raw
    encoded = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(encoded)) + encoded + data)
    return path


ROWS = [[3.0, 4.0, 0.0], [0.0, 0.0, 0.0], [0.5, -1.5, 2.0]]              # exact in float16 and bfloat16
UNIT = [dirfiles.normalize(r) for r in ROWS]


def _close(a, b, tol=1e-6):
    return all(abs(x - y) <= tol for ra, rb in zip(a, b) for x, y in zip(ra, rb)) and len(a) == len(b)


def test_npy_direction_files(tmp_path):
    np = pytest.importorskip("numpy")
    f32 = dirfiles.read_rows(dirfiles.write_rows(tmp_path / "ref.f32", ROWS), 3, 3)
    for dtype in ("<f2", "<f4", "<f8", ">f4", ">f2"):
        path = tmp_path / f"d{dtype[1:]}{'be' if dtype[0] == '>' else ''}.npy"
        np.save(path, np.array(ROWS, dtype=dtype))
        dirfiles.check_size(path, 3, 3)
        assert _close(dirfiles.read_rows(path, 3, 3), f32), dtype
        assert dirfiles.read_rows(path, 3, 3, renormalize=False) == ROWS
    np.save(tmp_path / "fortran.npy", np.asfortranarray(np.array(ROWS, dtype="<f4")))
    assert dirfiles.read_rows(tmp_path / "fortran.npy", 3, 3, renormalize=False) == ROWS
    with pytest.raises(dirfiles.DirectionFileError, match="another model"):
        dirfiles.check_size(tmp_path / "df4.npy", 4, 3)
    np.save(tmp_path / "three.npy", np.zeros((2, 3, 3), dtype="<f4"))
    with pytest.raises(dirfiles.DirectionFileError, match="2-D"):
        dirfiles.check_size(tmp_path / "three.npy", 3, 3)
    np.save(tmp_path / "int.npy", np.zeros((3, 3), dtype="<i4"))
    with pytest.raises(dirfiles.DirectionFileError, match="dtype"):
        dirfiles.check_size(tmp_path / "int.npy", 3, 3)
    np.save(tmp_path / "obj.npy", np.array([[None] * 3] * 3, dtype=object), allow_pickle=True)
    with pytest.raises(dirfiles.DirectionFileError, match="dtype"):              # never unpickled
        dirfiles.read_rows(tmp_path / "obj.npy", 3, 3)
    data = (tmp_path / "df4.npy").read_bytes()
    (tmp_path / "cut.npy").write_bytes(data[:-4])
    with pytest.raises(dirfiles.DirectionFileError, match="truncated"):
        dirfiles.check_size(tmp_path / "cut.npy", 3, 3)


def test_safetensors_direction_files(tmp_path):
    flat = [x for row in ROWS for x in row]
    f32 = struct.pack(f"<{len(flat)}f", *flat)
    raw = {"F32": f32, "F64": struct.pack(f"<{len(flat)}d", *flat), "F16": struct.pack(f"<{len(flat)}e", *flat),
           "BF16": b"".join(f32[i + 2:i + 4] for i in range(0, len(f32), 4))}     # upper half of every float32
    for dtype, data in raw.items():
        path = write_safetensors(tmp_path / f"{dtype}.safetensors", {"directions": (dtype, [3, 3], data),
                                                                    "other": ("F32", [3, 3], f32)})
        assert dirfiles.read_rows(path, 3, 3, renormalize=False) == ROWS, dtype
        assert _close(dirfiles.read_rows(path, 3, 3), UNIT)
    single = write_safetensors(tmp_path / "single.safetensors", {"bias": ("F32", [3], f32[:12]), "w": ("BF16", [3, 3], raw["BF16"])})
    assert dirfiles.read_rows(single, 3, 3, renormalize=False) == ROWS            # the only 2-D tensor
    with pytest.raises(dirfiles.DirectionFileError, match="another model"):
        dirfiles.check_size(single, 3, 4)
    two = write_safetensors(tmp_path / "two.safetensors", {"a": ("F32", [3, 3], f32), "b": ("F32", [3, 3], f32)})
    with pytest.raises(dirfiles.DirectionFileError, match="'directions'"):
        dirfiles.check_size(two, 3, 3)
    ints = write_safetensors(tmp_path / "i.safetensors", {"direction": ("I32", [3, 3], f32)})
    with pytest.raises(dirfiles.DirectionFileError, match="I32"):
        dirfiles.check_size(ints, 3, 3)
    bad = write_safetensors(tmp_path / "bad.safetensors", {"direction": ("F32", [3, 3], f32[:-4])})
    with pytest.raises(dirfiles.DirectionFileError, match="offsets"):
        dirfiles.check_size(bad, 3, 3)
    (tmp_path / "junk.safetensors").write_bytes(b"\xff" * 16)
    with pytest.raises(dirfiles.DirectionFileError):
        dirfiles.check_size(tmp_path / "junk.safetensors", 3, 3)


def test_layer_selection_spec():
    assert dirfiles.parse_layers("") is None and dirfiles.parse_layers(" ALL ", 4) is None
    assert dirfiles.parse_layers("8-10, 24", 30) == [8, 9, 10, 24]
    assert dirfiles.parse_layers("3,1,1-2", 4) == [1, 2, 3]
    assert dirfiles.parse_layers("99") == [99]                                     # syntax only without n_layers
    for spec, error in (("40", "does not exist"), ("5-2", "reversed"), ("a", "not a layer"), ("-1", "not a layer"),
                        ("1-", "not a layer")):
        with pytest.raises(dirfiles.LayerSpecError, match=error):
            dirfiles.parse_layers(spec, 36)


def make_model_folder(folder: Path, layers: int = 2, hidden: int = 4, template: str = "{{ tools }} enable_thinking") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(json.dumps({
        "architectures": ["Qwen3ForCausalLM"], "model_type": "qwen3", "num_hidden_layers": layers,
        "hidden_size": hidden, "max_position_embeddings": 40960, "torch_dtype": "bfloat16"}))
    (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": template}))
    (folder / "model.safetensors").write_bytes(b"\0" * 2048)
    return folder


def test_model_folder_reading(tmp_path):
    folder = read_model_folder(make_model_folder(tmp_path / "m"))
    assert (folder.n_layers, folder.hidden, folder.model_type) == (2, 4, "qwen3")
    assert folder.has_tools and folder.has_thinking and folder.context_length == 40960
    big = replace(folder, weight_bytes=8 * 1024 ** 3)                 # 8 GB of bf16 weights
    assert big.estimated_vram_mb("4bit") < big.estimated_vram_mb("8bit") < big.estimated_vram_mb("none")
    plain = read_model_folder(make_model_folder(tmp_path / "p", template="{{ messages }}"))
    assert not plain.has_tools and not plain.has_thinking
    with pytest.raises(ModelFolderError):
        read_model_folder(tmp_path / "nothing")


# ---------------------------------------------------------------------------
# Chat format
# ---------------------------------------------------------------------------

def test_messages_mapped_to_the_chat_template_format():
    converted = to_template_messages([
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u", "images": ["x"]},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": '{"path": "a"}'}}]},
        {"role": "tool", "content": "data", "tool_name": "read_file"},
    ])
    assert converted[1] == {"role": "user", "content": "u"}              # images dropped (text-only models)
    assert converted[2]["tool_calls"] == [{"type": "function", "function": {"name": "read_file", "arguments": {"path": "a"}}}]
    assert converted[3] == {"role": "tool", "content": "data", "name": "read_file"}


def _split(pieces, **kwargs):
    splitter = OutputSplitter(**kwargs)
    parts = [p for piece in pieces for p in splitter.feed(piece)] + splitter.finish()
    joined: dict[str, str] = {}
    for kind, text in parts:
        joined[kind] = joined.get(kind, "") + text
    return joined, splitter


def test_output_splitter_thinking_content_and_tool_calls():
    joined, splitter = _split(["<th", "ink>\nlet me", " think</th", "ink>\n\nHello", " <tool", "_call>{\"name\": \"a\"}</tool_call>"])
    assert joined == {"thinking": "\nlet me think", "content": "Hello "}
    assert splitter.tool_text == '<tool_call>{"name": "a"}</tool_call>'
    # the prompt already opened <think> (Qwen3 thinking templates)
    joined, _ = _split(["reasoning</think>answer"], in_think=True)
    assert joined == {"thinking": "reasoning", "content": "answer"}
    # without tools nothing is held back; a "<" that is not a marker is released at the end
    joined, splitter = _split(["a < b <tool_call>x"], parse_tools=False)
    assert joined == {"content": "a < b <tool_call>x"} and splitter.tool_text == ""
    joined, _ = _split(["x <"])
    assert joined == {"content": "x <"}


# ---------------------------------------------------------------------------
# Backend with a fake worker
# ---------------------------------------------------------------------------

class FakeWorker(BaseHTTPRequestHandler):
    bodies: list = []
    steers: list = []
    script: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/steer":
            FakeWorker.steers.append(body)
            data = json.dumps({"ok": True, "active": True}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        FakeWorker.bodies.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for event in FakeWorker.script:
            self.wfile.write((json.dumps(event) + "\n").encode())
        self.close_connection = True


class Handle:
    def __init__(self, url):
        self.base_url, self.headers, self.alive, self.device = url, {"X-Steering-Token": "t"}, True, "cpu"


@pytest.fixture()
def fake_worker_url():
    FakeWorker.bodies, FakeWorker.steers = [], []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeWorker)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def make_backend(tmp_path, worker_url=None, models=None):
    folder = make_model_folder(tmp_path / "qwen")
    direction = dirfiles.write_rows(tmp_path / "dir.f32", [[1.0, 0, 0, 0], [0, 1.0, 0, 0]])
    settings = SteeringSettings(models=models if models is not None else [
        {"name": "tiny", "path": str(folder), "direction": str(direction), "ffn_scale": -1.0,
         "schedule": [0.0, -1.0]}])
    ollama = OllamaClient("http://127.0.0.1:9")                   # never reached by these tests
    backend = SteeringBackend(settings, ollama, tmp_path / "data", parse_tool_calls=parse_text_tool_calls)
    ollama.add_backend(backend)
    if worker_url:
        async def ensure(item):
            return Handle(worker_url)
        backend._ensure_worker = ensure
    return backend, ollama


def test_client_maps_stream_tool_calls_and_usage(tmp_path, fake_worker_url):
    FakeWorker.script = [
        {"type": "start", "prompt_tokens": 42, "in_think": True},
        {"type": "token", "text": "check the"}, {"type": "token", "text": " file</think>\n\nOk, "},
        {"type": "token", "text": "reading.<tool_call>\n{\"name\": \"read_file\", \"arguments\": {\"path\": \"a.py\"}}"},
        {"type": "token", "text": "\n</tool_call>"},
        {"type": "done", "prompt_eval_count": 42, "eval_count": 17, "done_reason": "stop",
         "prompt_eval_duration": 300_000_000, "eval_duration": 1_700_000_000},       # P1-7: timed by the worker
    ]
    backend, ollama = make_backend(tmp_path, fake_worker_url)
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    messages = [{"role": "user", "content": "read a.py"}]

    async def main():
        chunks = [c async for c in ollama.chat_stream("tiny:steered", messages, tools=tools, think=True,
                                                      options={"temperature": 0.2, "num_ctx": 8192})]
        reply = await ollama.chat("tiny:steered", messages, tools=tools, think=True)
        return chunks, reply

    chunks, reply = asyncio.run(main())
    thinking = "".join(c["message"].get("thinking", "") for c in chunks)
    content = "".join(c["message"]["content"] for c in chunks)
    assert thinking == "check the file" and content == "Ok, reading."
    final = chunks[-1]
    assert final["done"] and final["prompt_eval_count"] == 42 and final["eval_count"] == 17
    assert final["prompt_eval_duration"] == 300_000_000 and final["eval_duration"] == 1_700_000_000
    assert final["message"]["tool_calls"] == [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]
    assert reply["content"] == "Ok, reading." and reply["thinking"] == "check the file" and reply["tool_calls"]
    body = FakeWorker.bodies[0]
    assert body["enable_thinking"] is True and body["tools"] == tools and body["options"]["temperature"] == 0.2
    assert body["steering"] == {"ffn": -1.0, "attn": 0.0, "schedule": [0.0, -1.0]}
    assert body["messages"] == [{"role": "user", "content": "read a.py"}]


def test_unknown_tool_text_stays_content_and_errors_are_clear(tmp_path, fake_worker_url):
    FakeWorker.script = [{"type": "start", "prompt_tokens": 3, "in_think": False},
                         {"type": "token", "text": "<tool_call>{\"name\": \"nope\"}</tool_call>"},
                         {"type": "done", "eval_count": 5}]
    backend, ollama = make_backend(tmp_path, fake_worker_url)
    tools = [{"type": "function", "function": {"name": "read_file"}}]
    reply = asyncio.run(ollama.chat("tiny:steered", [{"role": "user", "content": "x"}], tools=tools))
    assert "nope" in reply["content"] and "tool_calls" not in reply
    FakeWorker.script = [{"type": "start", "prompt_tokens": 3}, {"type": "error", "error": "out of memory"}]
    with pytest.raises(RuntimeError, match="out of memory"):
        asyncio.run(ollama.chat("tiny:steered", [{"role": "user", "content": "x"}]))


def test_live_scale_reaches_the_running_generation(tmp_path, fake_worker_url):
    backend, _ = make_backend(tmp_path)
    handle = Handle(fake_worker_url)
    assert backend.scales("tiny:steered")["ffn"] == -1.0
    backend._worker, backend._worker_model, backend._active = handle, "tiny:steered", 1
    current = asyncio.run(backend.set_live_scale("tiny:steered", ffn=1.5))
    assert current["ffn"] == 1.5 and FakeWorker.steers == [{"ffn": 1.5, "attn": 0.0}]
    body = backend._request_body(backend.get("tiny:steered"), [], None, None, None)
    assert body["steering"]["ffn"] == 1.5 and body["steering"]["schedule"] is None   # the live value wins
    assert asyncio.run(backend.set_live_scale("tiny:steered", ffn=1e6))["ffn"] == 100.0
    assert asyncio.run(backend.set_live_scale("tiny:steered", reset=True))["ffn"] == -1.0
    with pytest.raises(KeyError):
        asyncio.run(backend.set_live_scale("other:steered", ffn=1))
    backend._worker = None


def test_models_listed_with_badge_source_and_validation(tmp_path):
    backend, _ = make_backend(tmp_path)
    [info] = backend.model_infos()
    assert info.name == "tiny:steered" and info.source == "steered"
    assert info.has_tools and info.has_thinking and info.context_length == 8192
    assert steered_name("x") == "x:steered" and steered_name("x:steered") == "x:steered"
    bad = SteeredModel.from_dict({"name": "b", "path": str(tmp_path / "qwen"), "direction": str(tmp_path / "w.f32")})
    dirfiles.write_rows(tmp_path / "w.f32", [[1.0, 0, 0, 0]] * 3)          # 3 rows for a 2-layer model
    with pytest.raises(ValueError, match="another model"):
        backend.validate(bad)
    with pytest.raises(ValueError):
        SteeredModel.from_dict({"name": "q", "path": "x", "quantization": "2bit"})

    async def save_and_delete():
        saved = await backend.save_model({"name": "second", "path": str(tmp_path / "qwen"), "ffn_scale": 0.5})
        names = {m.name for m in backend.models()}
        deleted = await backend.delete_model("second")
        return saved, names, deleted

    saved, names, deleted = asyncio.run(save_and_delete())
    assert saved.name == "second" and names == {"tiny:steered", "second"} and deleted
    assert json.loads((tmp_path / "data" / "steering_models.json").read_text())["models"] == []


def test_plain_model_listed_without_the_steered_suffix(tmp_path):
    """FEAT-3: no direction = the folder itself, under its plain name; the old ':steered' name still reaches it."""
    assert model_name("run-7") == "run-7" and model_name("run-7:steered") == "run-7"
    assert model_name("run-7", "/d.f32") == "run-7:steered" and model_name("run-7:steered", "/d.f32") == "run-7:steered"
    assert plain_name(" a:steered ") == "a" and plain_name("qwen3:8b") == "qwen3:8b"
    assert SteeredModel.from_dict({"name": "", "path": "/runs/r1/adapter"}).name == "adapter"
    folder = str(tmp_path / "qwen")
    backend, _ = make_backend(tmp_path, models=[])
    backend._write_store([{"name": "ft:steered", "path": folder}])                       # as stored before G:001.0620
    backend._reload_models()
    assert [m.name for m in backend.models()] == ["ft"] and [i.name for i in backend.model_infos()] == ["ft"]
    assert backend.handles("ft") and backend.handles("ft:steered") and not backend.handles("ft:latest")
    assert backend.get("ft:steered") is backend.get("ft") and backend.scales("ft:steered")["steered"] is False

    async def edit():
        both = await backend.save_model({"name": "ft", "path": folder, "direction": str(tmp_path / "dir.f32")},
                                        previous_name="ft")
        names = {m.name for m in backend.models()}
        back = await backend.save_model({"name": "ft:steered", "path": folder}, previous_name="ft:steered")
        return both.name, names, back.name, {m.name for m in backend.models()}

    steered, names, plain, after = asyncio.run(edit())
    assert steered == "ft:steered" and names == {"ft:steered"} and plain == "ft" and after == {"ft"}
    assert asyncio.run(backend.delete_model("ft:steered")) and backend.models() == []      # the old name deletes it


def test_plain_name_never_taken_from_another_source():
    from engine.api.routes.integrations.steering import free_plain_name
    assert free_plain_name("run-7", {"qwen3:8b"}) == "run-7"
    assert free_plain_name("qwen3", {"qwen3:latest"}) == "qwen3-hf"
    assert free_plain_name("moe", {"moe", "moe-hf"}) == "moe-hf2"


def test_layers_field_validated_and_sent_to_the_worker(tmp_path):
    backend, _ = make_backend(tmp_path)
    item = SteeredModel.from_dict({"name": "l", "path": str(tmp_path / "qwen"), "layers": " 1 "})
    assert item.layers == "1" and item.worker_spec("cpu")["layers"] == "1"
    backend.validate(item)
    assert SteeredModel.from_dict({"name": "l", "path": "x", "layers": "ALL"}).layers == ""
    with pytest.raises(ValueError, match="Invalid layers"):
        SteeredModel.from_dict({"name": "l", "path": "x", "layers": "1-x"})
    item.layers = "0-5"                                                       # the folder has 2 layers
    with pytest.raises(ValueError, match="does not exist"):
        backend.validate(item)


def test_direction_files_of_every_format_listed_and_validated(tmp_path):
    backend, _ = make_backend(tmp_path)
    folder = backend.directions_dir
    folder.mkdir(parents=True)
    dirfiles.write_rows(folder / "a.f32", [[1.0, 0, 0, 0]] * 2, metadata={"component": "ffn_out"})
    raw = struct.pack("<8f", *([1.0, 0, 0, 0] * 2))
    write_safetensors(folder / "b.safetensors", {"directions": ("F32", [2, 4], raw)})
    (folder / "c.npy").write_bytes(b"x")
    (folder / "notes.txt").write_text("x")
    listed = {d["name"]: d for d in backend.list_directions()}
    assert set(listed) == {"a.f32", "b.safetensors", "c.npy"} and listed["a.f32"]["metadata"]["component"] == "ffn_out"
    backend.validate(SteeredModel.from_dict({"name": "s", "path": str(tmp_path / "qwen"), "direction": str(folder / "b.safetensors")}))
    with pytest.raises(ValueError, match="Invalid direction file"):
        backend.validate(SteeredModel.from_dict({"name": "s", "path": str(tmp_path / "qwen"), "direction": str(folder / "c.npy")}))


def test_lab_file_names_and_busy_refusal(tmp_path):
    backend, _ = make_backend(tmp_path)
    assert backend.direction_target("tone") == backend.directions_dir / "tone.f32"
    assert backend.direction_target("tone.f32") == backend.directions_dir / "tone.f32"
    for bad in ("../x", "a/b", "a\\b", ".hidden", "", "  "):
        with pytest.raises(ValueError, match="Invalid file name"):
            backend.direction_target(bad)
    dirfiles.write_rows(backend.directions_dir / "tone.f32", [[1.0]])
    with pytest.raises(ValueError, match="already exists"):
        backend.direction_target("tone")
    assert backend.direction_target("tone", overwrite=True).name == "tone.f32"
    with pytest.raises(KeyError):
        backend.build_direction("nope:steered", "x", ["a"], ["b"])
    with pytest.raises(ValueError, match="at least one target"):
        backend.build_direction("tiny:steered", "x", ["  "], ["b"])
    with pytest.raises(ValueError, match="numbers"):
        backend.sweep("tiny:steered", ["p"], "1,abc")
    with pytest.raises(ValueError, match="Invalid layers"):
        backend.sweep("tiny:steered", ["p"], "0,1", layers="7")
    backend._active = 1                                                       # a chat answer is being written
    with pytest.raises(RuntimeError, match="busy"):
        backend.sweep("tiny:steered", ["p"], "0,1")
    backend._active = 0


def test_lab_jobs_stream_through_the_worker(tmp_path, fake_worker_url):
    backend, ollama = make_backend(tmp_path, fake_worker_url)

    async def collect(stream):
        return [event async for event in stream]
    FakeWorker.script = [{"type": "progress", "done": 1, "total": 2}, {"type": "progress", "done": 2, "total": 2},
                         {"type": "done", "path": "p", "shape": [2, 4]}]
    events = asyncio.run(collect(backend.build_direction("tiny:steered", "tone", ["a", "b", "c"], ["x", "y"],
                                                         component="attn", pair_normalize=True)))
    assert [e["type"] for e in events] == ["progress", "progress", "done"]
    body = FakeWorker.bodies[-1]
    assert body["out"] == str(backend.directions_dir / "tone.f32") and body["component"] == "attn"
    assert body["pair_normalize"] is True and body["orthogonalize"] is True
    meta = body["metadata"]
    assert meta["model"] == str(tmp_path / "qwen") and meta["component"] == "attn_out" and meta["date"]
    assert (meta["target_prompts"], meta["contrast_prompts"], meta["pairs"]) == (3, 2, 2)
    FakeWorker.script = [{"type": "result", "prompt": "p", "scale": -1.0, "text": "a b", "words": 2},
                         {"type": "done"}]
    events = asyncio.run(collect(backend.sweep("tiny:steered", ["p", " "], "-1, 1e9", tokens=-5, layers="1")))
    assert events[0]["words"] == 2 and events[-1]["type"] == "done"
    assert FakeWorker.bodies[-1] == {"prompts": ["p"], "scales": [-1.0, 100.0], "tokens": 1, "layers": "1",
                                     "attn_scale": 0.0}
    FakeWorker.script = [{"type": "error", "error": "the steered model is busy"}]
    with pytest.raises(RuntimeError, match="busy"):
        asyncio.run(collect(backend.sweep("tiny:steered", ["p"], [0.0])))
    assert backend._active == 0 and not backend._generation_lock.locked()
    assert ollama.gpu._shared_users == 0


def test_vram_check_refuses_with_a_clear_message(tmp_path):
    from engine.llm.residency.memory_planner import GpuMemory
    backend, ollama = make_backend(tmp_path)
    item = backend.get("tiny:steered")

    async def small_gpu():
        return GpuMemory(total_mb=8000, used_mb=7900, free_mb=100, available=True)

    async def nothing_loaded(max_age=0):
        return []
    backend._gpu_probe = small_gpu
    ollama.loaded_models = nothing_loaded
    with pytest.raises(RuntimeError, match="MB of VRAM"):
        asyncio.run(backend.plan_device(item))

    async def big_gpu():
        return GpuMemory(total_mb=24000, used_mb=0, free_mb=24000, available=True)
    backend._gpu_probe = big_gpu
    assert asyncio.run(backend.plan_device(item)) == "cuda"
    item.device = "cpu"
    assert asyncio.run(backend.plan_device(item)) == "cpu"


def test_missing_torch_gives_a_clear_error(tmp_path):
    backend, ollama = make_backend(tmp_path)

    async def no_env(refresh=False):
        return {"python": None, "ok": False, "error": "No Python environment with torch and transformers was found"}
    backend.probe = no_env
    with pytest.raises(RuntimeError, match="torch and transformers"):
        asyncio.run(ollama.chat("tiny:steered", [{"role": "user", "content": "x"}]))


# ---------------------------------------------------------------------------
# Off by default: nothing changes for Ollama
# ---------------------------------------------------------------------------

class Recorder:
    """A backend double that records the calls it gets."""

    class Unavailable(Exception):
        pass

    def __init__(self, models, fail=False):
        self.models, self.fail, self.calls = set(models), fail, []

    def handles(self, model, messages=None):
        return model in self.models

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.calls.append(model)
        if self.fail:
            raise self.Unavailable()
        return {"role": "assistant", "content": f"from {id(self)}"}


def test_disabled_by_default_and_multi_backend_dispatch(services):
    assert services.settings.steering.models == []
    assert services.steering is not None and services.steering.models() == []
    assert services.ollama._backends_for("qwen3:8b", []) == []          # every call goes to Ollama as before
    assert services.ollama.dispatch is None and services.ollama.gpu._release_hooks == []
    assert services.steering.model_infos() == []

    client = OllamaClient("http://127.0.0.1:9")
    steering, llamacpp = Recorder({"a:steered"}), Recorder({"moe"})
    client.add_backend(steering)
    client.add_backend(steering)                                         # registered once
    client.dispatch = llamacpp                                           # the llama.cpp backend keeps its attribute
    assert client.backends == [steering]
    assert asyncio.run(client.chat("a:steered", [])) == {"role": "assistant", "content": f"from {id(steering)}"}
    assert asyncio.run(client.chat("moe", [])) == {"role": "assistant", "content": f"from {id(llamacpp)}"}
    assert steering.calls == ["a:steered"] and llamacpp.calls == ["moe"]


def test_registry_lists_steered_models_without_asking_ollama_again(tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo, ModelRegistry
    backend, _ = make_backend(tmp_path)

    class Ollama:
        calls = 0

        async def list_models(self):
            Ollama.calls += 1
            return []

    registry = ModelRegistry(Ollama(), tmp_path / "none")
    registry.extra_sources.append(backend.model_infos)
    registry.extra_sources.append(lambda: 1 / 0)                         # a broken source never breaks the list
    names = {m.name: m.source for m in asyncio.run(registry.refresh())}
    assert names == {"tiny:steered": "steered"}
    registry._cache["qwen3:8b"] = ModelInfo(name="qwen3:8b")
    registry.extra_sources[:] = []
    registry.sync_extra()
    assert set(registry._cache) == {"qwen3:8b"} and Ollama.calls == 1


def test_routes_owner_only_and_live_scale(isolated_settings, tmp_path):
    from fastapi.testclient import TestClient
    from engine.main import create_app
    app = create_app()
    folder = make_model_folder(tmp_path / "hf")
    good = dirfiles.write_rows(tmp_path / "good.f32", [[1.0, 0, 0, 0], [0, 1.0, 0, 0]])
    wrong = dirfiles.write_rows(tmp_path / "wrong.f32", [[1.0, 0, 0, 0]] * 5)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        services = app.state.services

        async def probe(refresh=False):
            return {"python": "/x/python", "ok": True, "torch": "2.6", "transformers": "5"}
        services.steering.probe = probe
        status = client.get("/api/steering").json()
        assert status["models"] == [] and status["environment"]["ok"] and status["worker"]["running"] is False
        assert client.put("/api/steering/models", json={"name": "a", "path": str(tmp_path / "missing")}).status_code == 400
        response = client.put("/api/steering/models", json={"name": "a", "path": str(folder), "direction": str(wrong)})
        assert response.status_code == 400 and "another model" in response.json()["detail"]
        response = client.put("/api/steering/models", json={"name": "a", "path": str(folder), "direction": str(good),
                                                             "ffn_scale": -1})
        assert response.status_code == 200 and response.json()["name"] == "a:steered" and response.json()["error"] is None

        async def ollama_models():
            return []
        services.models._client.list_models = ollama_models
        listed = {m["name"]: m for m in client.get("/api/models").json()}
        assert listed["a:steered"]["source"] == "steered" and listed["a:steered"]["tools"]
        assert client.post("/api/steering/scale", json={"model": "a:steered", "ffn": 0.5}).json()["ffn"] == 0.5
        assert client.get("/api/steering/scale", params={"model": "a:steered"}).json()["default_ffn"] == -1.0
        assert client.post("/api/steering/scale", json={"model": "zzz", "ffn": 1}).status_code == 404
        response = client.put("/api/steering/models", json={"name": "a", "path": str(folder), "direction": str(good),
                                                             "layers": "9"})
        assert response.status_code == 400 and "does not exist" in response.json()["detail"]
        assert client.post("/api/steering/build", json={"model": "a:steered", "name": "../x", "targets": ["t"],
                                                        "contrasts": ["c"]}).status_code == 400
        assert client.post("/api/steering/sweep", json={"model": "zzz", "prompts": ["p"]}).status_code == 404
        services.steering._active = 1
        assert client.post("/api/steering/sweep", json={"model": "a:steered", "prompts": ["p"]}).status_code == 409
        services.steering._active = 0
        assert client.delete("/api/steering/models/a:steered").status_code == 200
        assert "a:steered" not in {m["name"] for m in client.get("/api/models").json()}
    with TestClient(create_app()) as remote:                            # not the owner
        assert remote.get("/api/steering").status_code in (401, 403)
        assert remote.post("/api/steering/build", json={"model": "a", "name": "x", "targets": [], "contrasts": []}
                           ).status_code in (401, 403)
        assert remote.post("/api/steering/sweep", json={"model": "a", "prompts": []}).status_code in (401, 403)
        assert remote.put("/api/steering/models", json={"name": "a", "path": "x"}).status_code in (401, 403)


def test_lab_routes_stream_server_sent_events(isolated_settings, tmp_path, fake_worker_url):
    from fastapi.testclient import TestClient
    from engine.main import create_app
    app = create_app()
    folder = make_model_folder(tmp_path / "hf")
    good = dirfiles.write_rows(tmp_path / "good.f32", [[1.0, 0, 0, 0], [0, 1.0, 0, 0]])
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        backend = app.state.services.steering

        async def probe(refresh=False):
            return {"python": "/x/python", "ok": True, "torch": "2.6", "transformers": "5"}

        async def ensure(item):
            return Handle(fake_worker_url)
        backend.probe, backend._ensure_worker = probe, ensure
        assert client.put("/api/steering/models", json={"name": "a", "path": str(folder), "direction": str(good)}).status_code == 200
        FakeWorker.script = [{"type": "progress", "done": 1, "total": 1}, {"type": "done", "path": "x.f32", "shape": [2, 4]}]
        response = client.post("/api/steering/build", json={"model": "a:steered", "name": "v", "targets": ["t"],
                                                            "contrasts": ["c"]})
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert response.headers["content-type"].startswith("text/event-stream")
        assert [e["type"] for e in events] == ["progress", "complete", "done"] and events[1]["shape"] == [2, 4]
        FakeWorker.script = [{"type": "result", "prompt": "p", "scale": 0.0, "text": "x", "words": 1},
                             {"type": "error", "error": "boom"}]
        response = client.post("/api/steering/sweep", json={"model": "a:steered", "prompts": ["p"], "scales": "0,1"})
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert [e["type"] for e in events] == ["result", "error", "done"] and "boom" in events[1]["text"]
