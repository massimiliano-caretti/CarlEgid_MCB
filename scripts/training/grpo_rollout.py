"""
FEAT-11: who writes GRPO's groups of answers (lora_grpo.grpo_loss asks `generate` at every batch), chosen by
mlresearch.training_grpo_rollout (lora_backends.TrainingOptions.grpo_rollout -> plan["grpo_rollout"]):

  off           transformers' generate in the training process, on the model being trained (as before; the default)
  vllm          a vLLM server of its own (the carlegid_vllm environment: CARLEGID_VLLM_PYTHON, else
                ~/miniforge3/envs/carlegid_vllm/bin/python), started by the worker on a free loopback port with
                --enable-lora and VLLM_ALLOW_RUNTIME_LORA_UPDATING; it serves the BASE folder in 16 bits
  llama_server  llama-server (LLAMA_SERVER, else on the PATH, else under LLAMA_CPP_DIR / ~/llama.cpp), the base
                converted once to a 16-bit GGUF in <run>/rollout (convert_hf_to_gguf.py)

Keeping the sampler on the policy (the objective of lora_grpo assumes the answers come from the CURRENT weights: one
optimizer step per group, the ratio of PPO is 1): before every generation the trainable weights are fingerprinted (the
sum of each trainable tensor); when they changed since the last sync, the adapter is saved (peft save_pretrained) to
<run>/rollout/v<N> and handed over:
  vllm          POST /v1/load_lora_adapter {lora_name: policy-<N>, lora_path} then /v1/unload_lora_adapter of the
                previous one; every request names policy-<N>, so no answer can come from older weights
  llama_server  the adapter converted to GGUF (convert_lora_to_gguf.py) and llama-server RESTARTED with --lora on it:
                llama-server cannot load a new adapter file while it runs (its /lora-adapters only scales the ones it
                started with); a restart of a small model takes seconds
So the samples come from base + the adapter of this very step. What differs from the training forward: the server's
kernels and precision (vLLM / llama.cpp serve the base in 16 bits; a QLoRA run trains on its NF4 copy), a small gap
the GPU trial measures (the reward curve against off). The log-probabilities of the loss are always recomputed by the
trained model on the sampled tokens, as before.

Requests send the prompt as token ids (no re-tokenisation) and ask the token ids back (vLLM return_token_ids,
llama-server return_tokens), with every other sampler neutral (temperature 1, top-p 1, no top-k / min-p / penalties)
for training and temperature 0 for the greedy evaluation; an answer that ended on its own gets the end-of-sequence
token appended when the server left it out, so lora_grpo's mask stops where the server stopped.

Falls back to off, with one note in the run log, when the backend is missing (no vLLM environment, no llama-server or
converter), fails to start, or fails a request; and for a full fine-tuning (a server holds an adapter, not every
weight) or a run over several GPUs. Pure parts (tested with fakes): normalise, plan_choice, vllm_request,
llama_request, parse_vllm, parse_llama, completions, ServerRollout with an injected transport.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

BACKENDS = ("off", "vllm", "llama_server")
ALIASES = {"transformers": "off", "none": "off", "": "off", "llama-server": "llama_server", "llamacpp": "llama_server",
           "llama.cpp": "llama_server"}
FORBIDDEN_PORTS = range(8770, 8780)
VLLM_SHARE = 0.30                     # vLLM's share of the card (the training process holds the rest)
LORA_RANKS = (8, 16, 32, 64, 128, 256)
START_TIMEOUT_S = 600.0
REQUEST_TIMEOUT_S = 600.0
KEEP_VERSIONS = 2
NEUTRAL = {"top_k": 0, "top_p": 1.0, "min_p": 0.0, "typical_p": 1.0, "repeat_penalty": 1.0, "presence_penalty": 0.0,
           "frequency_penalty": 0.0, "dry_multiplier": 0.0, "xtc_probability": 0.0, "mirostat": 0}


def normalise(value: Any) -> str:
    """The backend a setting names ("off" for false / transformers / an unknown name)."""
    if value is False or value is None:
        return "off"
    name = ALIASES.get(str(value).strip().lower(), str(value).strip().lower())
    return name if name in BACKENDS else "off"


def plan_choice(requested: Any, full: bool) -> tuple[str, str]:
    """(the backend the plan keeps, a note for the plan); a full fine-tuning keeps transformers."""
    backend = normalise(requested)
    if backend == "off":
        return "off", ""
    if full:
        return "off", (f"GRPO answers: transformers, not {backend} (a full fine-tuning changes every weight; a server "
                       "holds only an adapter)")
    where = "a vLLM server" if backend == "vllm" else "llama-server"
    return backend, (f"GRPO answers written by {where} with the adapter of each step (not measured yet: "
                     "mlresearch.training_grpo_rollout); transformers if it is missing")


# --------------------------------------------------------------------------- #
# Requests and answers (pure)
# --------------------------------------------------------------------------- #

def vllm_request(model: str, prompt: list[int], group: int, max_new: int, eos: list[int], sampling: bool,
                 seed: int) -> dict:
    return {"model": model, "prompt": list(prompt), "n": group if sampling else 1, "max_tokens": int(max_new),
            "temperature": 1.0 if sampling else 0.0, "top_p": 1.0, "top_k": -1, "min_p": 0.0,
            "presence_penalty": 0.0, "frequency_penalty": 0.0, "repetition_penalty": 1.0, "seed": int(seed),
            "stop_token_ids": sorted(eos), "return_token_ids": True, "skip_special_tokens": False}


def llama_request(prompt: list[int], max_new: int, sampling: bool, seed: int) -> dict:
    return {"prompt": list(prompt), "n_predict": int(max_new), "temperature": 1.0 if sampling else 0.0,
            "seed": int(seed), "return_tokens": True, "cache_prompt": True, **NEUTRAL}


def parse_vllm(response: dict, group: int) -> list[tuple[list[int], bool]]:
    """[(token ids, ended on its own)] in the order of the choices; ValueError without token ids."""
    choices = sorted(response.get("choices") or [], key=lambda choice: int(choice.get("index", 0)))
    if len(choices) != group:
        raise ValueError(f"vLLM answered {len(choices)} of {group} answers")
    found = []
    for choice in choices:
        ids = choice.get("token_ids")
        if not isinstance(ids, list):
            raise ValueError("vLLM gave no token_ids (return_token_ids needs vLLM 0.10 or later)")
        found.append(([int(token) for token in ids], choice.get("finish_reason") == "stop"))
    return found


def parse_llama(response: dict) -> tuple[list[int], bool]:
    ids = response.get("tokens")
    if not isinstance(ids, list):
        raise ValueError("llama-server gave no tokens (return_tokens needs a build of 2025 or later)")
    ended = response.get("stop_type") == "eos" or bool(response.get("stopped_eos"))
    return [int(token) for token in ids], ended


def completions(answers: list[tuple[list[int], bool]], eos: list[int], pad: int, max_new: int) -> list[list[int]]:
    """Each answer at most max_new tokens, the end token appended when it ended on its own without it, then padded
    to the longest (the padding is masked by lora_grpo._completion_mask after the end token)."""
    rows = []
    for ids, ended in answers:
        ids = list(ids[:max_new])
        if ended and eos and (not ids or ids[-1] not in eos) and len(ids) < max_new + 1:
            ids.append(eos[0])
        rows.append(ids)
    width = max([1, *(len(row) for row in rows)])
    return [row + [pad] * (width - len(row)) for row in rows]


# --------------------------------------------------------------------------- #
# The rollouts
# --------------------------------------------------------------------------- #

class TransformersRollout:
    """transformers' generate on the trained model (the default, exactly as before)."""
    server = False

    def generate(self, model: Any, prompt_ids: Any, prompt_mask: Any, plan: dict, training: bool, tokenizer: Any,
                 eos: set, torch: Any, max_new: int) -> Any:
        sampling = {"do_sample": True, "temperature": 1.0, "top_p": 1.0} if training else {"do_sample": False}
        return model.generate(input_ids=prompt_ids, attention_mask=prompt_mask, use_cache=True,
                              max_new_tokens=max_new, pad_token_id=tokenizer.pad_token_id, **sampling)


def fingerprint(model: Any, torch: Any) -> tuple:
    """The sum of every trainable tensor: changes with any optimizer step, cheap next to a generation."""
    tensors = [parameter.detach().float().sum() for parameter in model.parameters() if parameter.requires_grad]
    return tuple(torch.stack(tensors).tolist()) if tensors else ()


class ServerRollout:
    """A server's answers on the adapter of this very step; `backend` starts, syncs and asks it (Vllm / Llama)."""
    server = True

    def __init__(self, backend: Any, fallback: Any = None, log: Callable[[str], None] = print):
        self.backend, self.fallback, self.log = backend, fallback or TransformersRollout(), log
        self.synced: tuple | None = None
        self.version, self.failed, self.calls = 0, "", 0

    def _sync(self, model: Any, torch: Any) -> None:
        mark = fingerprint(model, torch)
        if mark == self.synced:
            return
        self.version += 1
        self.backend.load(model, self.version)
        self.synced = mark

    def generate(self, model: Any, prompt_ids: Any, prompt_mask: Any, plan: dict, training: bool, tokenizer: Any,
                 eos: set, torch: Any, max_new: int) -> Any:
        if self.failed:
            return self.fallback.generate(model, prompt_ids, prompt_mask, plan, training, tokenizer, eos, torch,
                                          max_new)
        try:
            self._sync(model, torch)
            group = int(plan.get("grpo_generations") or 4) if training else 1
            rows = [[int(token) for token, keep in zip(ids, mask) if keep]
                    for ids, mask in zip(prompt_ids.tolist(), prompt_mask.tolist())][::group]
            self.calls += 1
            answers: list[tuple[list[int], bool]] = []
            for index, prompt in enumerate(rows):
                answers += self.backend.sample(prompt, group, max_new, sorted(eos), training,
                                               int(plan.get("seed") or 0) * 100003 + self.calls * 997 + index)
            pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else sorted(eos)[0]
            filled = completions(answers, sorted(eos), pad, max_new)
            tail = torch.tensor(filled, dtype=prompt_ids.dtype, device=prompt_ids.device)
            return torch.cat([prompt_ids, tail], dim=1)
        except Exception as exc:                          # noqa: BLE001 - the run goes on with transformers
            self.failed = f"{type(exc).__name__}: {str(exc)[:300]}"
            self.log(f"GRPO answers: {self.backend.name} failed ({self.failed}); transformers from now on")
            self.backend.close()
            return self.fallback.generate(model, prompt_ids, prompt_mask, plan, training, tokenizer, eos, torch,
                                          max_new)


# --------------------------------------------------------------------------- #
# The servers (started and stopped by the worker; the transport is injected in the tests)
# --------------------------------------------------------------------------- #

def post_json(url: str, body: dict, timeout: float = REQUEST_TIMEOUT_S) -> dict:  # pragma: no cover - a server
    import urllib.request

    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        text = response.read().decode() or "{}"
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text}


def free_port() -> int:
    """A free loopback port outside CarlEgid's 8770-8779."""
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port not in FORBIDDEN_PORTS:
            return port
    raise OSError("no free port")


def _child_dies_with_parent() -> None:  # pragma: no cover - Linux only
    try:
        import ctypes
        import signal

        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)           # PR_SET_PDEATHSIG: never an orphan server
    except (OSError, AttributeError):
        pass


class _Process:  # pragma: no cover - a server
    """A server process on a loopback port, stopped at exit; ready when GET <health> answers."""

    def __init__(self, command: list[str], port: int, health: str, env: dict | None = None):
        self.port, self.health = port, health
        self.base = f"http://127.0.0.1:{port}"
        self.process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        preexec_fn=_child_dies_with_parent if sys.platform == "linux" else None)
        atexit.register(self.stop)
        deadline = time.monotonic() + START_TIMEOUT_S
        import urllib.request

        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"{command[0]} exited: {(self.process.stderr.read() or b'')[-400:].decode()}")
            try:
                with urllib.request.urlopen(self.base + health, timeout=5) as response:
                    if response.status == 200:
                        return
            except OSError:
                time.sleep(1.0)
        self.stop()
        raise TimeoutError(f"{command[0]} not ready in {START_TIMEOUT_S:.0f} s")

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()


def _versions(folder: Path, keep: int = KEEP_VERSIONS) -> None:
    """Only the newest adapter versions stay in <run>/rollout (v<N>/ and its v<N>.gguf)."""
    found: dict[int, list[Path]] = {}
    for path in folder.glob("v*"):
        number = path.name[1:].removesuffix(".gguf")
        if number.isdigit():
            found.setdefault(int(number), []).append(path)
    for version in sorted(found)[:-keep]:
        for old in found[version]:
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)


def vllm_python() -> str | None:
    path = Path(os.environ.get("CARLEGID_VLLM_PYTHON") or
                Path.home() / "miniforge3" / "envs" / "carlegid_vllm" / "bin" / "python").expanduser()
    return str(path) if path.is_file() else None


class VllmBackend:  # pragma: no cover - a server (the protocol is tested through fakes)
    name = "vllm"

    def __init__(self, plan: dict, post: Callable[[str, dict], dict] = post_json, start: bool = True):
        self.plan, self.post, self.folder = plan, post, Path(plan["grpo_rollout_dir"])
        self.model, self.process = "", None
        if start:
            python = vllm_python()
            if python is None:
                raise FileNotFoundError("no vLLM environment (CARLEGID_VLLM_PYTHON or carlegid_vllm)")
            rank = next((size for size in LORA_RANKS if size >= int(plan.get("lora_rank") or 16)), LORA_RANKS[-1])
            port = free_port()
            command = [python, "-m", "vllm.entrypoints.openai.api_server", "--model", str(plan["grpo_base"]),
                       "--host", "127.0.0.1", "--port", str(port), "--served-model-name", "base",
                       "--enable-lora", "--max-lora-rank", str(rank), "--max-loras", "1",
                       "--gpu-memory-utilization", str(plan.get("grpo_rollout_share") or VLLM_SHARE),
                       "--max-model-len", str(int(plan.get("seq_len") or 2048)), "--enforce-eager",
                       "--dtype", "bfloat16" if plan.get("dtype") == "bf16" else "float16",
                       "--seed", str(int(plan.get("seed") or 0))]
            env = {**os.environ, "VLLM_ALLOW_RUNTIME_LORA_UPDATING": "True"}
            self.process = _Process(command, port, "/health", env)
        self.url = self.process.base if self.process else "http://fake"

    def load(self, model: Any, version: int) -> None:
        target = self.folder / f"v{version}"
        model.save_pretrained(str(target))
        name = f"policy-{version}"
        self.post(self.url + "/v1/load_lora_adapter", {"lora_name": name, "lora_path": str(target)})
        if self.model:
            self.post(self.url + "/v1/unload_lora_adapter", {"lora_name": self.model})
        self.model = name
        _versions(self.folder)

    def sample(self, prompt: list[int], group: int, max_new: int, eos: list[int], sampling: bool,
               seed: int) -> list[tuple[list[int], bool]]:
        response = self.post(self.url + "/v1/completions",
                             vllm_request(self.model, prompt, group, max_new, eos, sampling, seed))
        return parse_vllm(response, group if sampling else 1)

    def close(self) -> None:
        if self.process:
            self.process.stop()


def llama_tools() -> tuple[str | None, Any]:
    """(llama-server, llama.cpp's converters: lora_ollama.LlamaCpp)."""
    from lora_ollama import find_llamacpp

    found = find_llamacpp(os.environ.get("LLAMA_SERVER", ""))
    binary = os.environ.get("LLAMA_SERVER") or shutil.which("llama-server")
    if not binary and found.root is not None:
        binary = next((str(found.root / sub / "llama-server") for sub in ("build/bin", "bin", ".")
                       if (found.root / sub / "llama-server").is_file()), None)
    return binary, found


class LlamaBackend:  # pragma: no cover - a server (the protocol is tested through fakes)
    name = "llama_server"

    def __init__(self, plan: dict, post: Callable[[str, dict], dict] = post_json, start: bool = True):
        self.plan, self.post, self.folder = plan, post, Path(plan["grpo_rollout_dir"])
        self.process, self.url, self.base_gguf = None, "http://fake", self.folder / "base.gguf"
        self.slots = int(plan.get("grpo_generations") or 4)
        if start:
            self.binary, tools = llama_tools()
            if not self.binary or tools.convert_lora is None or tools.convert_hf is None:
                raise FileNotFoundError("llama-server or llama.cpp's convert_lora_to_gguf.py / convert_hf_to_gguf.py "
                                        "not found (LLAMA_SERVER, LLAMA_CPP_DIR)")
            self.tools = tools
            self.folder.mkdir(parents=True, exist_ok=True)
            if not self.base_gguf.is_file():
                subprocess.run([sys.executable, str(tools.convert_hf), str(self.plan["grpo_base"]), "--outtype",
                                "bf16" if plan.get("dtype") == "bf16" else "f16", "--outfile",
                                str(self.base_gguf)], check=True, capture_output=True, timeout=3600)

    def load(self, model: Any, version: int) -> None:
        target = self.folder / f"v{version}"
        model.save_pretrained(str(target))
        adapter = self.folder / f"v{version}.gguf"
        subprocess.run([sys.executable, str(self.tools.convert_lora), "--base", str(self.plan["grpo_base"]),
                        "--outtype", "f16", "--outfile", str(adapter), str(target)], check=True, capture_output=True,
                       timeout=600)
        self.close()
        port = free_port()
        context = int(self.plan.get("seq_len") or 2048) * self.slots
        self.process = _Process([self.binary, "-m", str(self.base_gguf), "--lora", str(adapter), "--host",
                                 "127.0.0.1", "--port", str(port), "-ngl", "999", "-c", str(context), "--parallel",
                                 str(self.slots), "--seed", str(int(self.plan.get("seed") or 0))], port, "/health")
        self.url = self.process.base
        _versions(self.folder)

    def sample(self, prompt: list[int], group: int, max_new: int, eos: list[int], sampling: bool,
               seed: int) -> list[tuple[list[int], bool]]:
        count = group if sampling else 1
        with ThreadPoolExecutor(max_workers=max(1, min(count, self.slots))) as pool:
            responses = list(pool.map(lambda index: self.post(self.url + "/completion", llama_request(
                prompt, max_new, sampling, seed + index)), range(count)))
        return [parse_llama(response) for response in responses]

    def close(self) -> None:
        if self.process:
            self.process.stop()
            self.process = None


_ACTIVE: dict[str, Any] = {}


def rollout_of(plan: dict, log: Callable[[str], None] = print, factories: dict | None = None) -> Any:
    """The process's rollout for this plan (made once): transformers unless a server backend starts."""
    backend = normalise(plan.get("grpo_rollout"))
    key = f"{backend}:{plan.get('grpo_rollout_dir', '')}"
    if key in _ACTIVE:
        return _ACTIVE[key]
    chosen: Any = TransformersRollout()
    if backend != "off":
        if not plan.get("grpo_rollout_dir") or not plan.get("grpo_base"):
            log(f"GRPO answers: {backend} needs the run's folder and base model; transformers")
        elif plan.get("method") == "full" or int(os.environ.get("WORLD_SIZE") or 1) > 1:
            log(f"GRPO answers: {backend} not used (a full fine-tuning or several GPUs); transformers")
        else:
            factory = (factories or {"vllm": VllmBackend, "llama_server": LlamaBackend})[backend]
            try:
                chosen = ServerRollout(factory(plan), log=log)
                log(f"GRPO answers: {backend}, the adapter synced before each group")
            except Exception as exc:                  # noqa: BLE001 - missing or failing: transformers
                log(f"GRPO answers: {backend} unavailable ({type(exc).__name__}: {str(exc)[:300]}); transformers")
    _ACTIVE[key] = chosen
    return chosen


__all__ = ["BACKENDS", "ServerRollout", "TransformersRollout", "completions", "fingerprint", "llama_request",
           "normalise", "parse_llama", "parse_vllm", "plan_choice", "rollout_of", "vllm_request"]
