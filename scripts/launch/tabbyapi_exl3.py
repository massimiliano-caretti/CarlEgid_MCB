"""
ExLlamaV3 + TabbyAPI on this computer (TODO_LIST RT-11, the owner's runtime study 2026-12-18): an EXL3 model kept
whole on the 8 GB GPU behind an OpenAI-compatible server, to be compared with the GGUF of the same model. Its own
environment, never a shared conda one: a venv with --system-site-packages over the comfyui environment's Python
(torch 2.11.0+cu128, only read), exllamav3 1.7.4's prebuilt wheel for that torch, TabbyAPI's base requirements.

    python scripts/launch/tabbyapi_exl3.py --check          imports only (exllamav3, TabbyAPI's main.py --help); no GPU
    python scripts/launch/tabbyapi_exl3.py --write-config   ~/.local/opt/tabbyAPI/config.yml (loopback, port 8798)
    python scripts/launch/tabbyapi_exl3.py --settings       the config/settings.local.yaml block (OFF) for CarlEgid
    python scripts/launch/tabbyapi_exl3.py --start          GPU (the owner's go): loads the model, waits for /health
    python scripts/launch/tabbyapi_exl3.py --stop           stops the server this script started

The environment was built once with (no shared environment is changed):
    ~/miniforge3/envs/comfyui/bin/python -m venv --system-site-packages ~/.local/opt/carlegid-exl3
    git clone --depth 1 https://github.com/theroyallab/tabbyAPI ~/.local/opt/tabbyAPI
    ~/.local/opt/carlegid-exl3/bin/python -m pip install -c ~/.local/opt/carlegid-exl3/constraints.txt \
        "exllamav3 @ <v1.7.4 release>/exllamav3-1.7.4+cu128.torch2.11.0-cp312-cp312-linux_x86_64.whl" \
        flash-linear-attention <TabbyAPI's pyproject dependencies, without its torch extras>
(constraints.txt pins torch 2.11.0+cu128, triton 3.6.0 and numpy 2.5.2 to the comfyui environment's own: nothing is
shadowed). If the comfyui environment's torch changes, the wheel must change with it (--check says so).

Memory on the RTX 3070 Laptop (8 GB): Qwen3.5-9B at 3.00 bpw is 6.0 GB on disk, of which 2.0 GB are the fp16
embeddings; 8 of its 32 layers hold a KV cache (full attention every 4th layer, 4 KV heads of 256): 16,384 tokens cost
about 512 MB at FP16 and 256 MB at Q8, so the cache is Q8 (8,8) with the 16,384-token context.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
VENV_PYTHON = HOME / ".local" / "opt" / "carlegid-exl3" / "bin" / "python"
TABBY = HOME / ".local" / "opt" / "tabbyAPI"
CONFIG = TABBY / "config.yml"
LOG = TABBY / "carlegid-tabby.log"
PID_FILE = TABBY / "carlegid-tabby.pid"
MODELS = HOME / "00_MODELLI_LLM"
MODEL = "Qwen3.5-9B-exl3-3.00bpw"
HOST, PORT = "127.0.0.1", 8798                   # loopback; never 8770-8779
CONTEXT = 16384
CACHE_MODE = "8,8"                               # Q8 keys and values: about 256 MB for 16,384 tokens
NEEDED_FREE_MB = 6500                            # weights on the GPU, the cache, the recurrent state and a margin
ENDPOINT = "tabby"                               # its models in CarlEgid: "<model>@tabby"
HEALTH_WAIT_S = 600


# --------------------------------------------------------------------------- #
# The configuration
# --------------------------------------------------------------------------- #

def config() -> dict:
    """TabbyAPI's config.yml: loopback only, no browser origin, no fetching, the model loaded at start."""
    return {
        "network": {"host": HOST, "port": PORT, "disable_auth": True, "allowed_origins": [],
                    "disable_fetch_requests": True, "send_tracebacks": False, "api_servers": ["OAI"],
                    "web_ui": False},
        "logging": {"log_prompt": False, "log_generation_params": False, "log_requests": False,
                    "log_job_text": False, "log_auth_keys": False},
        "model": {"model_dir": str(MODELS), "inline_model_loading": False, "use_dummy_models": False,
                  "model_name": MODEL, "backend": "exllamav3", "max_seq_len": CONTEXT, "cache_size": CONTEXT,
                  "cache_mode": CACHE_MODE, "gpu_split_auto": True, "vision": False},
    }


def settings_block() -> str:
    """The block for config/settings.local.yaml: the endpoint, OFF until remote_models.enabled is set to true."""
    return "\n".join([
        "remote_models:                 # ExLlamaV3 + TabbyAPI (scripts/launch/tabbyapi_exl3.py): OFF until enabled",
        "  enabled: false               # true = the endpoints below are offered as \"<model>@tabby\"",
        "  endpoints:",
        f"    {ENDPOINT}:",
        f"      base_url: http://{HOST}:{PORT}/v1",
        f"      models: [{MODEL}]",
        "      list_models: false",
        f"      context_window: {CONTEXT}",
        "      router: false",
        "      network_users: false",
        "      tools: true",
        "      vision: false",
        "      timeout_s: 600",
    ])


def write_config(path: Path = CONFIG) -> Path:
    import yaml

    path.write_text("# Written by CarlEgid's scripts/launch/tabbyapi_exl3.py --write-config\n"
                    + yaml.safe_dump(config(), sort_keys=False), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Checks (no GPU: CUDA_VISIBLE_DEVICES is empty)
# --------------------------------------------------------------------------- #

def _no_gpu_env() -> dict:
    return {**os.environ, "CUDA_VISIBLE_DEVICES": ""}


def check() -> list[tuple[str, bool, str]]:
    """(what, ok, detail): the venv, exllamav3 and its compiled extension, TabbyAPI's command line, the model."""
    found = []
    if not VENV_PYTHON.is_file():
        return [("venv", False, f"{VENV_PYTHON} is missing (module docstring: how it was built)")]
    code = ("import importlib.metadata as m, torch, exllamav3, exllamav3_ext; "
            "print(m.version('exllamav3'), torch.__version__)")
    done = subprocess.run([str(VENV_PYTHON), "-c", code], capture_output=True, text=True, env=_no_gpu_env(),
                          timeout=300)
    found.append(("import exllamav3", done.returncode == 0,
                  done.stdout.strip() or (done.stderr.strip().splitlines() or [""])[-1]))
    done = subprocess.run([str(VENV_PYTHON), "main.py", "--help"], cwd=str(TABBY), capture_output=True, text=True,
                          env=_no_gpu_env(), timeout=300)
    found.append(("TabbyAPI main.py --help", done.returncode == 0 and "--model-name" in done.stdout,
                  f"exit {done.returncode}"))
    model = MODELS / MODEL
    found.append(("model", (model / "config.json").is_file(), str(model)))
    found.append(("config", CONFIG.is_file(), f"{CONFIG} (--write-config)"))
    return found


# --------------------------------------------------------------------------- #
# Start and stop (GPU: the owner's go)
# --------------------------------------------------------------------------- #

def free_vram_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def healthy(timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/health", timeout=timeout) as answer:
            return answer.status == 200
    except OSError:
        return False


def start() -> int:
    if healthy():
        print(f"TabbyAPI already answers on {HOST}:{PORT}")
        return 0
    free = free_vram_mb()
    if free is not None and free < NEEDED_FREE_MB:
        print(f"Not started: {free} MB free on the GPU, {NEEDED_FREE_MB} needed (stop the other models first)")
        return 2
    if not CONFIG.is_file():
        write_config()
    with LOG.open("a", encoding="utf-8") as log:
        process = subprocess.Popen([str(VENV_PYTHON), "main.py", "--config", str(CONFIG)], cwd=str(TABBY),
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    PID_FILE.write_text(str(process.pid), encoding="utf-8")
    deadline = time.monotonic() + HEALTH_WAIT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            print(f"TabbyAPI exited {process.returncode}: see {LOG}")
            return 1
        if healthy():
            print(f"TabbyAPI ready on http://{HOST}:{PORT}/v1 (PID {process.pid}, log {LOG})")
            return 0
        time.sleep(2)
    print(f"TabbyAPI did not answer /health within {HEALTH_WAIT_S} s (PID {process.pid}, log {LOG})")
    return 1


def stop() -> int:
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        print("No TabbyAPI started by this script")
        return 0
    try:
        os.killpg(pid, signal.SIGTERM)
        for _ in range(30):
            if not Path(f"/proc/{pid}").exists():
                break
            time.sleep(1)
        else:
            os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    PID_FILE.unlink(missing_ok=True)
    print(f"TabbyAPI (PID {pid}) stopped")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ExLlamaV3 + TabbyAPI on this computer (RT-11)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="imports only, no GPU")
    action.add_argument("--write-config", action="store_true", help=f"write {CONFIG}")
    action.add_argument("--settings", action="store_true", help="the settings.local.yaml block (OFF)")
    action.add_argument("--start", action="store_true", help="GPU: load the model (the owner's go)")
    action.add_argument("--stop", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        rows = check()
        print(json.dumps(rows) if args.json else "\n".join(f"[{'ok' if ok else 'NO'}] {what}: {detail}"
                                                         for what, ok, detail in rows))
        return 0 if all(ok for _, ok, _ in rows) else 1
    if args.write_config:
        print(f"written {write_config()}")
        return 0
    if args.settings:
        print(settings_block())
        return 0
    return start() if args.start else stop()


if __name__ == "__main__":
    sys.exit(main())
