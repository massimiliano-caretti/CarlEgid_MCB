"""
The live check of the ComfyUI video pipeline on the 8 GB GPU (TODO T20): one Wan2.2-TI2V-5B clip, one extension
with an ACE-Step soundtrack muxed in, and a kill-and-resume in the middle of a segment. It runs on a STAGING copy of
CarlEgid (its own fresh data folder, engine on 8783, its own ComfyUI on 8785 started from the shared ComfyUI install
with every folder it writes redirected into the staging folder); the live CarlEgid and its ComfyUI are never touched.

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/video_crash_resume_run.py --stage <scratch>/staging_t20 \
        --staging-lock <scratch>/staging.lock --gpu-lock <scratch>/gpu.lock [--crash comfyui|engine] [--dry-run]

The minimal case set (one job does three of the four checks):
  1. POST /v1/videos {prompt, seconds: "3"}                       one segment (73 frames at 24 fps)
  2. POST /api/videos/extend {2 prompts, audio: music}             step 1 completes (+2 s), then during the sampling of
                                                                   step 2 the crash: --crash comfyui SIGKILLs the
                                                                   staging ComfyUI (default, an out-of-memory death),
                                                                   --crash engine SIGKILLs the staging engine and
                                                                   starts it again (a power cut; its orphan ComfyUI is
                                                                   reaped by the new engine)
  3. the journal: the job is interrupted and resumable with 1 of 2 steps done; POST /api/videos/jobs/{id}/resume
  4. the resumed job: only step 2 is generated (the result is exactly ext1 + ext2 + ext2_audio, no ext3; the status
     lines are recorded too: "Resuming from extension 2 of 2", never "Extension 1"), the step 1 file is unchanged
     (sha256); ffprobe: durations within DURATION_TOLERANCE_S of the expected ones, an AAC stream in the _audio file
Then the staging engine and its ComfyUI are stopped and ports 8783-8785 checked free.

Rules kept: the staging lock and the GPU lock are held for the whole run (the dry run takes only the staging lock,
it uses no GPU); nothing starts while a chat is in progress on the live CarlEgid or with less than --min-free-mb
of free VRAM (--release-idle first asks the live CarlEgid to free its idle models, as lora_backend_bench --release);
a watcher stops everything when a chat starts (exit 3, "yielded"); --budget-min caps the run (exit 4);
the live data/ folder is never the staging folder. Exit 2: not started (busy, locked, ports taken, refused).

--dry-run proves the command starts and stops cleanly without the GPU: locks, checks, the staging configuration,
the staging engine on 8783 (health, the /v1/videos route, a chat and an upload), the installed model files, then the
clean stop with the ports free and no ComfyUI started. The report is JSON (--out, default <stage>/report.json).
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import ExitStack, contextmanager
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
for folder in (PROJECT_DIR, PROJECT_DIR / "scripts" / "training", PROJECT_DIR / "integrations" / "cli"):
    sys.path.insert(0, str(folder))

ENGINE_PORT, INTERFACE_PORT, COMFY_PORT = 8783, 8784, 8785      # the owner's staging ports (never 8770-8782, 8786+)
STAGING_PORTS = (ENGINE_PORT, INTERFACE_PORT, COMFY_PORT)
ENGINE_START_S, ENGINE_STOP_S = 240, 60
POLL_S = 2.0
DURATION_TOLERANCE_S = 0.25
CLIP_SECONDS = "3"
CLIP_PROMPT = "a small sailing boat on a calm sea at sunset, gentle waves, slow camera pan"
EXTEND_PROMPTS = ["the boat sails slowly towards the horizon", "the sun sets and the sky turns purple"]
AUDIO_STYLE = "calm cinematic, warm, peaceful seaside"
RESUME_KEY = "Resuming from extension {index} of {total}"
STEP_KEY = "Extension {index} of {total}: generating the continuation"
MODEL_FILES = ("Wan2.2-TI2V-5B-Q8_0.gguf", "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "wan2.2_vae.safetensors",
               "acestep_v1.5_turbo.safetensors", "qwen_0.6b_ace15.safetensors", "ace_1.5_vae.safetensors")
STAGING_OFF = ("telegram", "discord", "matrix", "signal", "email", "browser_extension")


class NotStarted(RuntimeError):
    """A precondition failed: nothing was run (exit 2)."""


class Yielded(RuntimeError):
    """A chat started on the live CarlEgid: everything stopped (exit 3)."""


class OverBudget(RuntimeError):
    """--budget-min passed (exit 4)."""


def log(text: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)


# --------------------------------------------------------------------------- #
# Locks, the live CarlEgid, the GPU, the ports
# --------------------------------------------------------------------------- #

@contextmanager
def flock(path: Path, wait_s: float, name: str):
    """The exclusive lock of `path` (the coordinator's staging / GPU lock), waiting at most wait_s."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a")
    deadline = time.monotonic() + wait_s
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise NotStarted(f"the {name} lock is held by another run: {path}") from None
                time.sleep(5)
        log(f"{name} lock held: {path}")
        yield
    finally:
        handle.close()                       # closing releases the lock


def chats_active() -> list:
    from lora_backend_bench import chats_active as live_chats

    return live_chats()


def free_vram_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return int(out.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


# --------------------------------------------------------------------------- #
# The staging configuration and engine
# --------------------------------------------------------------------------- #

def staging_settings(stage: Path, args) -> dict:
    """The versioned settings (+ the local overlay of the checkout, when present) with the staging overlay."""
    from engine.core.settings import load_raw_config, merge_config

    raw = load_raw_config(PROJECT_DIR / "config" / "settings.yaml")
    raw.pop("staging", None)
    comfy = stage / "comfyui"
    for name in ("output", "temp", "input", "user"):
        (comfy / name).mkdir(parents=True, exist_ok=True)
    overlay = {
        "server": {"engine_host": "127.0.0.1", "engine_port": ENGINE_PORT, "interface_port": INTERFACE_PORT,
                   "artifacts_port": 0, "lan_access": False, "account_required": False, "https": False},
        "paths": {"data_dir": str(stage / "data")},
        "llamacpp": {"models": []},                    # never a second llama-server next to ComfyUI on 8 GB
        "router": {"enabled": False},
        "residency": {"external_wait_s": 0},
        "integrations": {"openai_api": {"api_key": ""}, "avatar_photo": {"enabled": False},
                         "mcp_serve": {"http": False},
                         **{channel: {"enabled": False} for channel in STAGING_OFF}},
        "editor_completion": {"enabled": False},
        "comfyui": {
            "base_url": f"http://127.0.0.1:{COMFY_PORT}", "root_dir": str(Path(args.comfy_root).expanduser()),
            "python_executable": str(Path(args.comfy_python).expanduser()), "autostart": True,
            "generation_timeout_s": args.segment_timeout_s, "free_llm_vram_before": True,
            "free_comfy_vram_after": True,
            # the shared install stays read only: everything ComfyUI writes goes into the staging folder
            "extra_args": ["--output-directory", str(comfy / "output"), "--temp-directory", str(comfy / "temp"),
                           "--input-directory", str(comfy / "input"), "--user-directory", str(comfy / "user"),
                           "--database-url", "sqlite:///:memory:"],
            "video_model": {"width": args.width, "height": args.height, "length": args.extend_frames,
                            **({"steps": args.steps} if args.steps else {})},
            "music_model": {"checkpoint": args.music_checkpoint},
        },
    }
    return merge_config(raw, overlay)


class Staging:
    """The staging engine (and, through it, its ComfyUI on COMFY_PORT)."""

    def __init__(self, stage: Path, settings: dict):
        import yaml

        self.stage = stage
        self.config = stage / "settings.yaml"
        self.config.write_text(yaml.safe_dump(settings, sort_keys=False, allow_unicode=True), encoding="utf-8")
        self.env = {**os.environ, "CARLEGID_CONFIG": str(self.config), "CARLEGID_STAGING": "1",
                    "CARLEGID_LOCAL_CONFIG": str(stage / "no-local-overlay.yaml"),   # merged already: no 2nd overlay
                    "PYTHONDONTWRITEBYTECODE": "1"}       # inherited by ComfyUI: no __pycache__ in the shared install
        self.process: subprocess.Popen | None = None
        self.url = f"http://127.0.0.1:{ENGINE_PORT}"

    def start(self) -> float:
        started = time.monotonic()
        out = (self.stage / "engine.out").open("ab")
        self.process = subprocess.Popen([engine_python(), "-m", "engine.main"], cwd=PROJECT_DIR, env=self.env,
                                        stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        out.close()
        deadline = started + ENGINE_START_S
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"the staging engine exited (code {self.process.returncode}): "
                                   f"{self.stage / 'engine.out'}")
            try:
                with urllib.request.urlopen(f"{self.url}/api/health", timeout=3):
                    return round(time.monotonic() - started, 1)
            except (urllib.error.URLError, OSError):
                time.sleep(1)
        raise RuntimeError(f"the staging engine did not answer in {ENGINE_START_S} s: {self.stage / 'engine.out'}")

    def stop(self) -> dict:
        """A clean stop (the engine stops the ComfyUI it started); a staging ComfyUI left over is killed."""
        stopped = time.monotonic()
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(ENGINE_STOP_S)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(10)
        leftover = self.comfy_pid()
        if leftover:
            log(f"staging ComfyUI {leftover} still running after the engine stopped: killed")
            kill_group(leftover)
        for _ in range(30):
            if not any(port_open(port) for port in STAGING_PORTS):
                break
            time.sleep(1)
        return {"stop_s": round(time.monotonic() - stopped, 1), "leftover_comfyui_killed": bool(leftover),
                "ports_free": not any(port_open(port) for port in STAGING_PORTS)}

    def comfy_pid(self) -> int | None:
        """The PID of the staging ComfyUI, only when it really is the one on COMFY_PORT (never the live one)."""
        try:
            pid = int((self.stage / "data" / "comfyui.pid").read_text().split()[0])
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except (OSError, ValueError, IndexError):
            return None
        words = [part.decode(errors="replace") for part in argv]
        ok = "main.py" in words and "--port" in words and words[words.index("--port") + 1] == str(COMFY_PORT)
        return pid if ok else None

    def kill_engine(self) -> None:
        assert self.process is not None
        self.process.kill()                       # SIGKILL: no shutdown step runs (a power cut for the engine)
        self.process.wait(10)


def engine_python() -> str:
    """The engine's Python (CARLEGID_PYTHON, else the chatbot_llm environment, else this one)."""
    configured = os.environ.get("CARLEGID_PYTHON")
    default = Path.home() / "miniforge3" / "envs" / "chatbot_llm" / "bin" / "python"
    return configured or (str(default) if default.is_file() else sys.executable)


def kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)            # started in its own session by the server manager
    except ProcessLookupError:
        pass


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

class Run:
    def __init__(self, staging: Staging, args, out: Path):
        from carlegid_cli.client import EngineClient

        self.staging, self.args, self.out_dir = staging, args, out
        self.client = EngineClient(staging.url, None, timeout=60)
        self.deadline = time.monotonic() + args.budget_min * 60
        self.yielded = threading.Event()
        self.report: dict = {"steps": {}}

    # -- the watcher: a chat on the live CarlEgid stops everything ------------
    def watch(self) -> threading.Thread:
        def loop() -> None:
            while not self.yielded.is_set():
                if chats_active():
                    log("a chat started on the live CarlEgid: yielding")
                    self.yielded.set()
                    pid = self.staging.comfy_pid()
                    if pid:
                        kill_group(pid)           # frees the GPU at once
                    return
                time.sleep(5)
        thread = threading.Thread(target=loop, daemon=True)
        thread.start()
        return thread

    def check(self) -> None:
        if self.yielded.is_set():
            raise Yielded("a chat started on the live CarlEgid")
        if time.monotonic() > self.deadline:
            raise OverBudget(f"over the budget of {self.args.budget_min} minutes")

    def wait(self, read, done, what: str, every: float = POLL_S) -> dict:
        while True:
            self.check()
            state = read()
            if done(state):
                return state
            time.sleep(every)

    # -- 1. one segment through the Videos API -------------------------------
    def clip(self) -> Path:
        started = time.monotonic()
        video = self.client.post("/v1/videos", {"prompt": CLIP_PROMPT, "seconds": CLIP_SECONDS})
        log(f"/v1/videos {video['id']} {video['size']}, {video['seconds']} s")
        final = self.wait(lambda: self.client.get(f"/v1/videos/{video['id']}"),
                          lambda v: v["status"] in ("completed", "failed"), "the clip")
        if final["status"] != "completed":
            raise RuntimeError(f"the clip failed: {final.get('error')}")
        target = self.out_dir / "clip.mp4"
        with urllib.request.urlopen(f"{self.staging.url}/v1/videos/{video['id']}/content", timeout=120) as answer:
            target.write_bytes(answer.read())
        self.report["steps"]["clip"] = {"seconds": round(time.monotonic() - started, 1), "size": final["size"],
                                        **probe(target)}
        return target

    # -- 2-4. the extension job, the crash and the resume ----------------------
    def job(self, job_id: str) -> dict:
        try:
            return self.client.get(f"/api/videos/jobs/{job_id}")
        except Exception as exc:                  # the engine restarting: polled again
            return {"state": "unreachable", "error": str(exc)}

    def extend_crash_resume(self, clip: Path) -> None:
        conversation = self.client.create_conversation()
        source = self.client.upload_file(conversation["id"], clip)
        started = time.monotonic()
        job = self.client.post("/api/videos/extend", {"file_id": source["id"], "prompts": EXTEND_PROMPTS,
                                                      "audio": "music", "audio_style": AUDIO_STYLE})
        data = self.staging.stage / "data"

        def sampling_step_two() -> bool:
            state = self.job(job["id"])
            if state.get("state") not in ("running", "unreachable"):
                raise RuntimeError(f"the extension ended before step 2: {state}")
            # step 1's file is written once step 1 is joined: a sampler running after it is step 2's (music comes later)
            return "step" in (state.get("status_params") or {}) and any(data.rglob("*_ext1.mp4"))

        self.wait(sampling_step_two, bool, "the sampling of step 2", every=1.0)
        step_one = sorted(data.rglob("*_ext1.mp4"))
        if len(step_one) != 1:
            raise RuntimeError(f"step 1 file not found: {step_one}")
        step_one_hash = sha256(step_one[0])
        time.sleep(self.args.kill_after_s)
        self.check()
        killed = time.monotonic()
        if self.args.crash == "comfyui":
            pid = self.staging.comfy_pid()
            if not pid:
                raise RuntimeError("the staging ComfyUI is not running")
            log(f"SIGKILL to the staging ComfyUI (PID {pid}) during step 2")
            kill_group(pid)
            failed = self.wait(lambda: self.job(job["id"]), lambda s: s.get("state") != "running", "the failure")
            crash = {"mode": "comfyui", "job_state": failed.get("state"), "error": failed.get("error"),
                     "failed_after_s": round(time.monotonic() - killed, 1)}
        else:
            log("SIGKILL to the staging engine during step 2")
            orphan = self.staging.comfy_pid()
            self.staging.kill_engine()
            restart_s = self.staging.start()
            crash = {"mode": "engine", "restart_s": restart_s, "orphan_comfyui": orphan,
                     "orphan_reaped": bool(orphan) and not Path(f"/proc/{orphan}").exists()}
        info = self.client.get(f"/api/chat/{conversation['id']}/interrupted")["interrupted"] or {}
        crash["interrupted"] = {key: info.get(key) for key in ("reason", "error", "job_details")}
        details = (info.get("job_details") or [{}])[0]
        crash["resumable_after_step_1"] = details.get("resumable") is True and details.get("done") == 1 \
            and details.get("total") == 2
        self.report["steps"]["crash"] = crash
        if not crash["resumable_after_step_1"]:
            raise RuntimeError(f"the job is not resumable after step 1: {info}")

        resumed = time.monotonic()
        self.client.post(f"/api/videos/jobs/{job['id']}/resume")
        resumed_seen: list[dict] = []

        def finished() -> bool:
            state = self.job(job["id"])
            seen = {"key": state.get("status_key"), "params": state.get("status_params")}
            if seen["key"] and (not resumed_seen or resumed_seen[-1] != seen):
                resumed_seen.append(seen)
            return state.get("state") in ("done", "error")

        self.wait(finished, bool, "the resumed job", every=0.5)
        final = self.job(job["id"])
        if final.get("state") != "done":
            raise RuntimeError(f"the resumed job failed: {final.get('error')}")
        messages = self.client.get_conversation(conversation["id"]).get("messages") or []
        files = [Path(a["path"]) for a in (messages[-1].get("attachments") or [])]
        regenerated_one = any(s["key"] == STEP_KEY and (s["params"] or {}).get("index") == 1 for s in resumed_seen)
        self.report["steps"]["resume"] = {
            "seconds": round(time.monotonic() - resumed, 1),
            "said_resuming_from_2": any(s["key"] == RESUME_KEY and (s["params"] or {}).get("index") == 2
                                        for s in resumed_seen),
            "step_1_generated_again": regenerated_one,
            "step_1_unchanged": step_one[0].exists() and sha256(step_one[0]) == step_one_hash,
            "files": [path.name for path in files],
            # step 1 made again would have produced <clip>_ext2 from the clip and <clip>_ext3 after it
            "files_as_expected": [path.name for path in files] == [
                step_one[0].name, step_one[0].name.replace("_ext1.mp4", "_ext2.mp4"),
                step_one[0].name.replace("_ext1.mp4", "_ext2_audio.mp4")] and not any(data.rglob("*_ext3.mp4")),
        }
        self.report["steps"]["extend_total_s"] = round(time.monotonic() - started, 1)
        clip_s = self.report["steps"]["clip"]["duration"]
        per_step = (self.args.extend_frames - 1) / 24.0       # the first frame of each continuation is dropped
        expected = {"_ext1.mp4": clip_s + per_step, "_ext2.mp4": clip_s + 2 * per_step}
        probes = {}
        for path in files:
            found = probe(path)
            suffix = next((s for s in expected if path.name.endswith(s)), None)
            if path.name.endswith("_audio.mp4"):
                found["expected_s"] = round(clip_s + 2 * per_step, 2)
            elif suffix:
                found["expected_s"] = round(expected[suffix], 2)
            if "expected_s" in found:
                found["duration_ok"] = abs(found["duration"] - found["expected_s"]) <= DURATION_TOLERANCE_S
            probes[path.name] = found
        self.report["steps"]["probes"] = probes


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                         capture_output=True, text=True, timeout=60).stdout
    data = json.loads(out or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {"duration": round(float((data.get("format") or {}).get("duration") or 0.0), 3),
            "size": f"{video.get('width')}x{video.get('height')}", "video_codec": video.get("codec_name"),
            "frames": int(video.get("nb_frames") or 0), "audio_codec": audio.get("codec_name") if audio else None}


def installed_models() -> dict:
    """Where each model file of the run is (the shared models folder and ComfyUI's own), read only."""
    roots = [Path.home() / "00_MODELLI_LLM", Path.home() / "ComfyUI" / "models"]
    found = {}
    for name in MODEL_FILES:                      # at most three folders down: never a walk of the whole models tree
        patterns = (name, f"*/{name}", f"*/*/{name}", f"*/*/*/{name}")
        hit = next((path for root in roots if root.is_dir() for pattern in patterns for path in root.glob(pattern)),
                   None)
        found[name] = str(hit) if hit else None
    return found


def verdict(report: dict) -> bool:
    steps = report.get("steps") or {}
    resume = steps.get("resume") or {}
    probes = steps.get("probes") or {}
    audio = [p for name, p in probes.items() if name.endswith("_audio.mp4")]
    return bool(resume.get("files_as_expected") and not resume.get("step_1_generated_again")
                and resume.get("step_1_unchanged") and len(probes) == 3 and audio and audio[0]["audio_codec"] == "aac"
                and all(p.get("duration_ok", False) for p in probes.values()))


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def stop_staging(staging: Staging, stage: Path, args, report: dict) -> None:
    """Stops the staging engine and its ComfyUI, checks the ports and removes the staging data (--keep-data keeps it)."""
    try:
        report["stop"] = staging.stop()
    except Exception as exc:                          # reported; the caller's own error is never hidden by this one
        report["stop"] = {"error": f"{type(exc).__name__}: {exc}"}
    if not args.keep_data:
        shutil.rmtree(stage / "data", ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stage", required=True, help="the staging folder (never inside data/)")
    parser.add_argument("--staging-lock", required=True, help="the coordinator's staging lock file")
    parser.add_argument("--gpu-lock", default="", help="the coordinator's GPU lock file (required unless --dry-run)")
    parser.add_argument("--lock-wait-s", type=float, default=0, help="how long to wait for a held lock (0: refuse)")
    parser.add_argument("--crash", choices=("comfyui", "engine"), default="comfyui")
    parser.add_argument("--dry-run", action="store_true", help="start and stop the staging engine, no GPU")
    parser.add_argument("--budget-min", type=float, default=45)
    parser.add_argument("--min-free-mb", type=int, default=7000, help="free VRAM needed to start")
    parser.add_argument("--release-idle", action="store_true",
                        help="ask the live CarlEgid to free its IDLE models first (POST /api/system/release, as "
                             "lora_backend_bench --release; nothing running is touched)")
    parser.add_argument("--width", type=int, default=512)
    parser.add_argument("--height", type=int, default=288)
    parser.add_argument("--extend-frames", type=int, default=49, help="frames of each extension (24 fps)")
    parser.add_argument("--steps", type=int, default=0, help="sampler steps (0: the configured ones)")
    parser.add_argument("--kill-after-s", type=float, default=15, help="seconds of step 2's sampling before the kill")
    parser.add_argument("--segment-timeout-s", type=int, default=900, help="comfyui.generation_timeout_s")
    parser.add_argument("--music-checkpoint", default="acestep_v1.5_turbo.safetensors")
    parser.add_argument("--comfy-root", default="~/ComfyUI")
    parser.add_argument("--comfy-python", default="~/miniforge3/envs/comfyui/bin/python")
    parser.add_argument("--out", default="")
    parser.add_argument("--keep-data", action="store_true", help="keep the staging data folder")
    args = parser.parse_args(argv)

    stage = Path(args.stage).expanduser().resolve()
    out = Path(args.out) if args.out else stage / "report.json"
    report: dict = {"started": time.strftime("%Y-%m-%dT%H:%M:%S"), "dry_run": args.dry_run, "crash": args.crash,
                    "size": f"{args.width}x{args.height}", "extend_frames": args.extend_frames,
                    "project": str(PROJECT_DIR)}
    began = time.monotonic()
    code = 0
    staging: Staging | None = None
    previous = signal.signal(signal.SIGTERM, lambda *_: sys.exit(4))   # `timeout`: the finally still stops staging
    try:
        if (PROJECT_DIR / "data") in (stage, *stage.parents):
            raise NotStarted("the staging folder must not be inside data/")
        if not args.dry_run and not args.gpu_lock:
            raise NotStarted("--gpu-lock is required for a real run")
        with ExitStack() as locks:
            locks.enter_context(flock(Path(args.staging_lock), args.lock_wait_s, "staging"))
            if not args.dry_run:
                locks.enter_context(flock(Path(args.gpu_lock), args.lock_wait_s, "GPU"))
            if chats_active():
                raise NotStarted("a chat is in progress on the live CarlEgid")
            taken = [port for port in STAGING_PORTS if port_open(port)]
            if taken:
                raise NotStarted(f"staging ports already in use: {taken} (another staging instance?)")
            for tool in ("ffmpeg", "ffprobe"):
                if not shutil.which(tool):
                    raise NotStarted(f"{tool} is not installed")
            report["models"] = installed_models()
            missing = [name for name, path in report["models"].items() if path is None]
            if missing:
                raise NotStarted(f"model files not installed: {missing}")
            if args.release_idle and not args.dry_run:
                from lora_backend_bench import release_idle

                report["released_idle"] = release_idle()
            free = free_vram_mb()
            report["free_vram_mb"] = free
            if not args.dry_run and (free is None or free < args.min_free_mb):
                raise NotStarted(f"free VRAM {free} MB < {args.min_free_mb} MB: the GPU is busy")
            if stage.joinpath("data").exists():
                raise NotStarted(f"{stage / 'data'} exists: a fresh staging data folder is required")
            stage.mkdir(parents=True, exist_ok=True)
            staging = Staging(stage, staging_settings(stage, args))
            # LIFO: staging (engine, its ComfyUI and their VRAM) stops BEFORE the staging and GPU locks are released,
            # whatever happens below; the next run in the queue never finds the ports or the GPU still taken
            locks.callback(stop_staging, staging, stage, args, report)
            report["engine_start_s"] = staging.start()
            log(f"staging engine up on {staging.url} in {report['engine_start_s']} s")
            run = Run(staging, args, stage)
            report["steps"] = run.report["steps"]          # filled step by step: a failed run still reports how far
            if args.dry_run:
                report["v1_videos"] = run.client.get("/v1/videos")
                conversation = run.client.create_conversation()
                sample = stage / "upload_check.txt"
                sample.write_text("staging upload check\n", encoding="utf-8")
                report["upload_kind"] = run.client.upload_file(conversation["id"], sample).get("kind")
                report["comfyui_started"] = staging.comfy_pid() is not None
            else:
                run.watch()
                clip = run.clip()
                run.extend_crash_resume(clip)
                report.update(run.report)
                report["passed"] = verdict(report)
                code = 0 if report["passed"] else 1
    except NotStarted as exc:
        report["not_started"] = str(exc)
        code = 2
    except Yielded as exc:
        report["yielded"] = str(exc)
        code = 3
    except (OverBudget, SystemExit) as exc:
        report["stopped"] = str(exc) or "terminated"
        code = 4
    except Exception as exc:                          # the run itself failed: reported, staging still stopped
        report["failed"] = f"{type(exc).__name__}: {exc}"
        code = 1
    finally:
        if staging is not None and "stop" not in report:      # normally stopped already, inside the locks
            stop_staging(staging, stage, args, report)
        report["minutes"] = round((time.monotonic() - began) / 60, 1)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        log(f"report: {out} (exit {code})")
        signal.signal(signal.SIGTERM, previous)
    return code


if __name__ == "__main__":
    sys.exit(main())
