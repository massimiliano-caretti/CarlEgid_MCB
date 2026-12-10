"""
Directional steering worker: a separate process that holds ONE Hugging Face model with the steering
hooks and generates token by token. Started by the engine (engine/llm/activation_steering/backend/) with the
Python of an environment that has torch + transformers; it listens on 127.0.0.1 only and requires
the token the engine passes in CARLEGID_STEERING_TOKEN.

  GET  /health      state, loaded model, versions
  POST /load        {path, direction, layers, device, dtype, quantization[, nf4_keep_bf16]}   (idempotent)
  POST /generate    {messages, tools, enable_thinking, options, steering: {ffn, attn, schedule}}
                    -> NDJSON lines: start, token..., done | error
  POST /steer       {ffn, attn}: live scale, applied from the NEXT token of the running generation
  POST /build       {targets, contrasts, component, pair_normalize, orthogonalize, out, metadata}
                    -> NDJSON lines: progress {done, total}..., done {path, shape} | error
  POST /sweep       {prompts, scales, tokens, layers, attn_scale} -> NDJSON lines: result..., done | error
                    (/build and /sweep use the loaded model and are refused while a chat answer is generated)
  POST /unload      frees the model (and the VRAM)
  POST /shutdown

`python -m engine.llm.activation_steering.worker --probe` prints the environment (versions, optional packages)
without loading anything.
"""

from __future__ import annotations

import argparse
import gc
import hmac
import importlib.util
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine.llm.activation_steering.cli import DEFAULT_SYSTEM

TOKEN_HEADER = "X-Steering-Token"


def probe() -> dict:
    """Versions of the packages the worker needs (no model, no GPU memory)."""
    info: dict = {"python": sys.executable, "torch": None, "transformers": None,
                  "bitsandbytes": importlib.util.find_spec("bitsandbytes") is not None,
                  "accelerate": importlib.util.find_spec("accelerate") is not None}
    try:
        import torch
        info["torch"] = torch.__version__
        info["cuda_build"] = bool(torch.version.cuda)
    except Exception as exc:                          # noqa: BLE001 - reported to the engine as text
        info["error"] = f"torch: {exc}"
    try:
        import transformers
        info["transformers"] = transformers.__version__
    except Exception as exc:                          # noqa: BLE001
        info["error"] = f"transformers: {exc}"
    return info


class WorkerState:
    """The loaded model, its hooks and the controller of the running generation."""

    def __init__(self):
        import torch                                   # noqa: F401 - fail early if missing
        from engine.llm.activation_steering import steer_core
        self.core = steer_core
        self.model = None
        self.tokenizer = None
        self.spec: dict | None = None
        self.direction_path = ""
        self.direction_layers = ""
        self.hooks = None
        self.controller = steer_core.ScaleController(0.0, 0.0)
        self.generation_lock = threading.Lock()
        self.generating = False
        self.task: str | None = None                   # build | sweep while a research lab job runs
        self.kept_bf16 = 0                             # INF-9: linear layers of an NF4 load kept in bf16
        self.own_decode = None                         # INF-7: decode_loop.OwnDecode when the load asks for it
        self.last_used = time.time()

    # ------------------------------------------------------------------ #

    def _dtype(self, name: str, device: str):
        import torch
        if name and name != "auto":
            return getattr(torch, name)
        if device.startswith("cuda"):
            return torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        return torch.float32

    def load(self, spec: dict) -> dict:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        core = self.core
        model_key = {k: spec.get(k) for k in ("path", "device", "dtype", "quantization", "nf4_keep_bf16")}
        if self.model is None or {k: (self.spec or {}).get(k) for k in model_key} != model_key:
            self.unload()
            self.kept_bf16 = 0
            path = str(Path(spec["path"]).expanduser())
            device = spec.get("device") or "auto"
            if device == "auto":
                device = "cuda" if torch.cuda.is_available() else "cpu"
            if device.startswith("cuda") and not torch.cuda.is_available():
                raise core.SteeringError("CUDA is not available in the worker environment: set device to cpu")
            kwargs: dict = {}
            quantization = spec.get("quantization") or "none"
            if quantization in ("8bit", "4bit"):
                if not device.startswith("cuda"):
                    raise core.SteeringError("8/4-bit quantization needs a CUDA GPU")
                missing = [p for p in ("bitsandbytes", "accelerate") if importlib.util.find_spec(p) is None]
                if missing:
                    raise core.SteeringError(f"{quantization} quantization needs {' and '.join(missing)} in the worker "
                                             f"environment ({sys.executable}); install them there or use quantization none")
                from transformers import BitsAndBytesConfig
                from engine.llm.activation_steering import nf4_keep
                keep = nf4_keep.keep_plan(nf4_keep.read_config(path), spec.get("nf4_keep_bf16") or "off") \
                    if quantization == "4bit" else None                  # INF-9: layers kept in bf16 (off: none)
                kwargs["quantization_config"] = BitsAndBytesConfig(**nf4_keep.bnb_options(
                    quantization, self._dtype(spec.get("dtype") or "auto", device), keep))
                kwargs["device_map"] = {"": device}
                self.kept_bf16 = len(keep.modules) - 1 if keep and keep.modules else 0   # lm_head not counted
            dtype = self._dtype(spec.get("dtype") or "auto", device)
            # A model folder on disk only: a path that is not one is never looked up (or downloaded) on the Hub
            kwargs["local_files_only"] = True
            from engine.llm.activation_steering.model_files import adapter_base
            base = adapter_base(Path(path))                 # FEAT-3: a LoRA adapter on its local base
            tokenizer = AutoTokenizer.from_pretrained(path if (Path(path) / "tokenizer_config.json").is_file()
                                                      else str(base or path), local_files_only=True)
            weights = str(base or path)
            try:
                model = AutoModelForCausalLM.from_pretrained(weights, dtype=dtype, **kwargs)
            except TypeError:                          # transformers < 4.56
                model = AutoModelForCausalLM.from_pretrained(weights, torch_dtype=dtype, **kwargs)
            if base is not None:
                if importlib.util.find_spec("peft") is None:
                    raise core.SteeringError(f"a LoRA adapter needs peft in the worker environment ({sys.executable})")
                from peft import PeftModel
                model = PeftModel.from_pretrained(model, path, is_trainable=False)
                if quantization == "none":
                    model = model.merge_and_unload()       # a plain model again: the steering hooks find its layers
            if "quantization_config" not in kwargs:
                model.to(device)
            model.eval()
            self.model, self.tokenizer, self.spec = model, tokenizer, dict(spec)
            self.direction_path = ""
        self._load_direction(spec.get("direction") or "", spec.get("layers") or "")
        self.spec = dict(spec)
        self._own_decode(spec)
        self.last_used = time.time()
        return self.health()

    def _own_decode(self, spec: dict) -> None:
        """INF-7 / INF-8: the own decode loop when the load names it (steering.decode_loop; absent when off, and
        then this module is never imported); rebuilt at every load, its runner at the next answer."""
        self.own_decode = None
        if spec.get("decode_loop"):
            from engine.llm.activation_steering import decode_loop
            from engine.llm.activation_steering.model_files import adapter_base
            path = Path(str(spec.get("path") or "")).expanduser()
            folder = adapter_base(path) or path                 # INF-8 reads the base's 16-bit weights
            self.own_decode = decode_loop.OwnDecode(int4=bool(spec.get("decode_int4")), source_dir=str(folder))

    def _tokens(self, ids: list[int], options, eos: list[int]):
        if self.own_decode is not None:
            return self.own_decode.tokens(self.model, ids, self.controller, options, eos)
        return self.core.generate_tokens(self.model, ids, self.controller, options, eos)

    def _load_direction(self, path: str, layers_spec: str = "") -> None:
        core = self.core
        if (path, layers_spec) == (self.direction_path, self.direction_layers) and (self.hooks is not None or not path):
            return
        if self.hooks is not None:
            self.hooks.remove()
            self.hooks = None
        self.direction_path = self.direction_layers = ""
        if not path:
            return
        from engine.llm.activation_steering.directions import parse_layers
        layers, hidden = core.model_shape(self.model)
        selected = parse_layers(layers_spec, layers)
        device = next(self.model.parameters()).device
        directions = core.load_directions(str(Path(path).expanduser()), layers, hidden, device)
        # Attached to the controller: the hooks are registered only while a scale is non-zero
        self.hooks = core.SteeringHooks(self.model, directions, self.controller, layers=selected).attach()
        self.direction_path, self.direction_layers = path, layers_spec

    def unload(self) -> None:
        if self.hooks is not None:
            self.hooks.remove()
        self.model = self.tokenizer = self.hooks = self.spec = self.own_decode = None
        self.direction_path = self.direction_layers = ""
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:                              # noqa: BLE001
            pass

    def health(self) -> dict:
        info = {"ok": True, "loaded": self.spec, "generating": self.generating, "task": self.task}
        if self.model is not None:
            info["device"] = str(next(self.model.parameters()).device)
            info["layers"], info["hidden"] = self.core.model_shape(self.model)
            info["kept_bf16"] = self.kept_bf16
        if self.own_decode is not None:
            info["decode_loop"] = self.own_decode.status()      # INF-7 (absent when off)
        return info

    # ------------------------------------------------------------------ #

    def generate(self, body: dict, write) -> None:
        core = self.core
        if self.model is None:
            raise core.SteeringError("no model loaded")
        steering = body.get("steering") or {}
        ids, in_think = core.render_prompt(self.tokenizer, body.get("messages") or [], body.get("tools"),
                                           body.get("enable_thinking"))
        context = int(body.get("max_context") or 0)
        if context and len(ids) >= context:
            raise core.SteeringError(f"the prompt has {len(ids)} tokens, more than the context of {context}")
        options = core.SamplingOptions.from_ollama(body.get("options"), int(body.get("max_new_tokens") or 1024))
        if context:
            options.max_new_tokens = max(1, min(options.max_new_tokens, context - len(ids)))
        self.controller.configure(float(steering.get("ffn", 0.0) if self.hooks else 0.0),
                                  float(steering.get("attn", 0.0) if self.hooks else 0.0),
                                  steering.get("schedule") if self.hooks else None)
        write({"type": "start", "prompt_tokens": len(ids), "in_think": in_think, "steered": self.hooks is not None})
        stream = core.TextStream(self.tokenizer)
        eos = core.eos_token_ids(self.model, self.tokenizer)
        count, reason = 0, "length"
        started = first = time.perf_counter()               # P1-7: timed like Ollama (prefill to the first token)
        for token, ffn, attn in self._tokens(ids, options, eos):
            if not count:
                first = time.perf_counter()
            count += 1
            if token in eos:
                reason = "stop"
                break
            text = stream.push(token)
            if text:
                write({"type": "token", "text": text, "ffn": ffn, "attn": attn})
        tail = stream.flush()
        if tail:
            write({"type": "token", "text": tail})
        ended = time.perf_counter()
        write({"type": "done", "prompt_eval_count": len(ids), "eval_count": count, "done_reason": reason,
               "prompt_eval_duration": int((first - started) * 1e9), "eval_duration": int((ended - first) * 1e9)})

    # ------------------------------------------------------------------ #
    # Research lab (Settings > Steering): build a direction, compare scales

    def _encode(self, prompt: str, system: str) -> list[int]:
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        return self.core.render_prompt(self.tokenizer, messages, enable_thinking=False)[0]

    def _detach_chat_hooks(self) -> None:
        """The chat steering stays out of a lab job (it would edit the captured activations / the sweep)."""
        self.controller.configure(0.0, 0.0)
        if self.hooks is not None:
            self.hooks.sync(0.0, 0.0)

    def build(self, body: dict, write) -> None:
        """Direction from target / contrast prompts with the loaded model, written to body["out"] (.f32 + .json)."""
        from engine.llm.activation_steering.directions import write_rows
        core = self.core
        if self.model is None:
            raise core.SteeringError("no model loaded")
        targets, contrasts = list(body.get("targets") or []), list(body.get("contrasts") or [])
        out = str(body.get("out") or "")
        if not out:
            raise core.SteeringError("no output file")
        system = body.get("system", DEFAULT_SYSTEM)
        self._detach_chat_hooks()
        direction = core.build_direction(
            self.model, lambda prompt: self._encode(prompt, system), targets, contrasts,
            component=body.get("component") or "ffn", pair_normalize=bool(body.get("pair_normalize")),
            orthogonalize=bool(body.get("orthogonalize", True)),
            progress=lambda done, total: write({"type": "progress", "done": done, "total": total}))
        path = write_rows(out, direction.tolist(), metadata=dict(body.get("metadata") or {}))
        write({"type": "done", "path": str(path), "shape": list(direction.shape)})

    def sweep(self, body: dict, write) -> None:
        """Greedy answers of every prompt at every FFN scale with the loaded direction file (one line per pair)."""
        from engine.llm.activation_steering.directions import parse_layers
        core = self.core
        if self.model is None:
            raise core.SteeringError("no model loaded")
        if self.hooks is None:
            raise core.SteeringError("the model has no direction file: set one before comparing scales")
        layers = body.get("layers")
        selected = parse_layers(self.direction_layers if layers in (None, "") else layers, len(self.hooks.layers))
        self._detach_chat_hooks()
        for result in core.sweep(self.model, self.tokenizer, self.hooks.directions, list(body.get("prompts") or []),
                                 [float(x) for x in body.get("scales") or []], int(body.get("tokens") or 160),
                                 float(body.get("attn_scale") or 0.0), body.get("system", DEFAULT_SYSTEM),
                                 enable_thinking=False, layers=selected):
            write({"type": "result", **result})
        write({"type": "done"})


def make_handler(state: WorkerState, token: str, server_ref: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):            # quiet: the engine keeps its own log
            pass

        def _authorized(self) -> bool:
            if token and not hmac.compare_digest(self.headers.get(TOKEN_HEADER) or "", token):
                self._json(403, {"error": "forbidden"})
                return False
            return True

        def _json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length) or b"{}") if length else {}

        def do_GET(self):
            if not self._authorized():
                return
            if self.path == "/health":
                self._json(200, state.health())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._authorized():
                return
            core = state.core
            try:
                body = self._body()
                if self.path == "/steer":
                    state.controller.set_live(body.get("ffn"), body.get("attn"))
                    self._json(200, {"ok": True, "active": state.generating})
                elif self.path == "/load":
                    with state.generation_lock:
                        self._json(200, state.load(body))
                elif self.path == "/unload":
                    with state.generation_lock:
                        state.unload()
                    self._json(200, {"ok": True})
                elif self.path == "/shutdown":
                    self._json(200, {"ok": True})
                    threading.Thread(target=server_ref["server"].shutdown, daemon=True).start()
                elif self.path == "/generate":
                    self._generate(body)
                elif self.path in ("/build", "/sweep"):
                    self._lab(self.path[1:], body)
                else:
                    self._json(404, {"error": "not found"})
            except (core.SteeringError, ValueError, KeyError, OSError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:                   # noqa: BLE001 - any failure becomes a clear error
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def _generate(self, body: dict) -> None:
            with state.generation_lock:
                state.generating = True
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()

                def write(event: dict) -> None:
                    self.wfile.write((json.dumps(event) + "\n").encode())
                    self.wfile.flush()
                try:
                    state.generate(body, write)
                except (BrokenPipeError, ConnectionResetError):
                    pass                                # the engine closed the stream: generation stopped
                except Exception as exc:               # noqa: BLE001
                    try:
                        write({"type": "error", "error": str(exc) if isinstance(exc, state.core.SteeringError)
                               else f"{type(exc).__name__}: {exc}"})
                    except OSError:
                        pass
                finally:
                    state.generating = False
                    state.last_used = time.time()
                    self.close_connection = True

        def _lab(self, task: str, body: dict) -> None:
            """build / sweep: refused (409) while a chat answer or another job holds the model."""
            if not state.generation_lock.acquire(blocking=False):
                busy = "a chat answer is being generated" if state.generating else f"a {state.task or 'load'} is running"
                self._json(409, {"error": f"the steered model is busy ({busy}): try again when it has finished"})
                return
            try:
                state.task = task
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()

                def write(event: dict) -> None:
                    self.wfile.write((json.dumps(event) + "\n").encode())
                    self.wfile.flush()
                try:
                    getattr(state, task)(body, write)
                except (BrokenPipeError, ConnectionResetError):
                    pass                                # the engine closed the stream: the job stopped
                except Exception as exc:               # noqa: BLE001
                    try:
                        write({"type": "error", "error": str(exc) if isinstance(exc, (state.core.SteeringError, ValueError))
                               else f"{type(exc).__name__}: {exc}"})
                    except OSError:
                        pass
            finally:
                state.task = None
                state.last_used = time.time()
                state.generation_lock.release()
                self.close_connection = True
    return Handler


def _watch_parent(parent_pid: int, server) -> None:
    """The worker never outlives the engine that started it."""
    while True:
        time.sleep(2)
        if os.getppid() != parent_pid:
            server.shutdown()
            return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--probe", action="store_true", help="print the environment as JSON and exit")
    args = parser.parse_args()
    if args.probe:
        print(json.dumps(probe()))
        return
    state = WorkerState()
    server_ref: dict = {}
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state, os.environ.get("CARLEGID_STEERING_TOKEN", ""),
                                                                    server_ref))
    server.daemon_threads = True
    server_ref["server"] = server
    threading.Thread(target=_watch_parent, args=(os.getppid(), server), daemon=True).start()
    print(json.dumps({"ready": True, "port": server.server_address[1]}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
