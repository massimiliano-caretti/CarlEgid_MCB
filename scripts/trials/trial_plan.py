"""
Every trial left (the owner's list of 2026-12-10, plus every switch still waiting for a measure, 2026-12-11), in its
fixed order, with each trial's cap, what it checks, how it was shortened, how it pauses for a chat, the switches it
judges, its command (an existing script, or a thin wrapper of scripts/trials/ around the existing code) and how its
key numbers and verdicts are read back (trial_collect.py). scripts/trials/run_all.py runs it; nothing here runs.

GPU lane, one at a time:
  quiet block (times measured: the CPU lane has not started): latency and the engine screens (their own staging
  copies), the GPU benches (PC-5.1, INF-7/8, the engine and media switches' benches), then the editor block (PC-2.4);
  then the shared staging copy's trials (PC-5.4 + 5.3, PC-7.5, PC-7 + PC-8 A, PC-3.2, SDK 9, PC-2.3), PC-8's reviewer,
  the judge's validation, the chat and media screens (their own copies); after the CPU lane is over (times again):
  the training switches, the coding screens, PC-8 C live, the 4-task OpenHands comparison and the minimal loop.
CPU lane, beside the GPU lane from PC-5.4 on (never beside a trial that measures times): PC-3.1, the Docker smoke,
PC-8's localization, then agent A's extra CPU trials (plan_cpu_extra.py, when present).
Owner 2026-12-10/11: every trial fits in 5 hours of trial time (TOTAL_CAP_MIN); the GPU lane's caps with the staging
setup stay under GPU_CAP_MIN, its expected time under GPU_EXPECTED_MIN.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from trial_collect import (COLLECTORS, collect_docker, collect_editor_live, collect_facts, collect_inf7,  # noqa: E402,F401
                           collect_localization, collect_pc51, collect_review, collect_smoke)

ROOT = HERE.parents[1]
GPU, CPU = "gpu", "cpu"
MIN_FREE_GB = 20
TRAINING_MODULES = ("torch", "transformers", "peft", "bitsandbytes")
DOCKER_INSTALL = "sudo apt install docker-compose-v2"
OPENHANDS_IMAGE = "ghcr.io/openhands/agent-canvas:1.46.0"      # eval/plans/ca0-trials4.yaml frozen.openhands_image
VISION_MODEL = "qwen3-vl:8b"
GGUF = Path.home() / "00_MODELLI_LLM" / "qwen3.5-4b" / "qwen3.5-4b.llamacpp.gguf"
YARN_GGUF_NAME = "qwen3-1.7b-q8_0.gguf"                        # --base-model written as a GGUF by --prepare
TOTAL_CAP_MIN = 300                                           # the owner's 5 hours (the hard stop)
GPU_CAP_MIN = 285                                             # every GPU trial to its cap, staging setup included
GPU_EXPECTED_MIN = 245                                        # about 4 h (2026-12-11: agent A's two GPU trials,
                                                              # YaRN and the triggers in; the "if time remains"
                                                              # block apart: IF_TIME, after both lanes)
REVIEW_TASKS = ("01_invoice_rounding", "19_js_double_discount")
TEAM_TASK = "01_invoice_rounding"
SKIPPED_BY_OWNER = (
    ("PC-2.1.D cloud step A/B", "not trialled (owner 2026-12-11): opt-in, OpenRouter budget 0 (agent A marks it)"),
    ("PC-5.3 gate as a separate trial", "not needed: the gate runs inside PC-5.4's trial, on that run's output"))
# Nothing is left for later (owner 2026-12-11): PC-3.1's A/B is agent A's cpu-container-ab, PC-3.3's SSH its
# cpu-ssh-remote (a local OpenSSH container), the image / video LoRA its trial gpu-media-lora (this computer's models).
PENDING_LATER: tuple[tuple[str, str], ...] = ()


@dataclass
class Ctx:
    """What the commands need: folders, Pythons, models and, once started, the staging engine."""
    out: Path                                   # data/trials/<date>
    work: Path                                  # scratch repositories, in a folder with no hidden part
    python: str = sys.executable
    training_python: str = ""
    base_model: str = ""
    model: str = "qwen3.5:9b"
    editor_model: str = "qwen3.5:4b"            # also the chat, media and engine screens' model
    engine: str = ""                            # the staging engine's URL, once it runs
    staging_env: dict = field(default_factory=dict)
    staging_error: str = ""
    date: str = ""
    samples: Path | None = None                 # screen_samples.py's folder
    preparation: dict | None = None             # {step: {why, seconds}} of this run's preparation (trial_preparation)
    vision_ok: bool = False                     # VISION_MODEL in Ollama (the frame-labels step)
    skip_text: dict = field(default_factory=dict)   # agent A's SKIP_TEXT (plan_cpu_extra.py), never merged globally

    def env(self, engine: bool) -> dict:
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        cli = str(ROOT / "integrations" / "cli")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [cli, env.get("PYTHONPATH", "")]))
        if engine:
            env.update(self.staging_env)
        return env

    def facts(self, trial: str) -> Path:
        return self.out / f"{trial}.facts.json"

    def sample_dir(self) -> Path:
        return self.samples or self.work / "samples"

    def yarn_gguf(self) -> Path:
        """The Qwen3-1.7B folder as a GGUF (hf_to_gguf.py, the preparation): YaRN's screen, the self-calibration."""
        return self.work / "yarn" / YARN_GGUF_NAME


@dataclass(frozen=True)
class Trial:
    id: str
    item: str
    title: str
    lane: str
    cap_min: float
    estimate_min: float
    checks: str
    command: Callable[[Ctx], list[str]]
    reduced: str = ""                           # how it was shortened ('' = as planned): never a full measurement
    pause: str = "freeze"                       # supervise.py: freeze | yield | self
    staging: bool = False                       # needs the shared staging engine
    needs: tuple[str, ...] = ()                 # preconditions (PRECONDITIONS names) without which it is skipped
    quiet: bool = False                         # measures times: the CPU lane must be over first
    opens_cpu_lane: bool = False                # the CPU lane starts beside this trial
    collect: str = "facts"                      # how the key numbers are read (trial_collect.COLLECTORS)
    own_staging: bool = False                   # starts its own staging copies: the shared one is stopped before it
    switches: tuple[str, ...] = ()              # the switches it judges (one verdict line each, switch_verdicts.jsonl)
    verdicts: str = "file"                      # how they are read (trial_collect.VERDICT_READERS)
    cannot_show: str = ""                       # what the reduced run cannot show
    if_time: bool = False                       # the "if time remains" block: after the GPU lane and the CPU lane,
                                                # only when the trial time left is at least its cap
    resumable: bool = False                     # keeps a checkpoint (<trial>.checkpoint.json): stopped by the owner's
                                                # --free-gpu, it goes on from it (trial_runner.py)
    prepares: tuple[str, ...] = ()              # the preparation steps it reads (trial_preparation.STEPS: samples,
                                                # yarn_gguf); a run prepares only its trials' steps


def _script(*parts: str) -> str:
    return str(ROOT.joinpath(*parts))


def _wrapper(name: str, ctx: Ctx, trial: str, *extra: str) -> list[str]:
    return [ctx.python, _script("scripts", "trials", name), "--facts", str(ctx.facts(trial)), *extra]


def group_switches(group: str) -> tuple[str, ...]:
    """Every switch a screens group judges: its screens, then the ones it marks not_measured with why."""
    module = importlib.import_module(f"screens_{group}")
    return tuple(s.switch for s in module.SCREENS) + tuple(n.switch for n in getattr(module, "NOT_TRIALLED", ()))


SCREEN_SLOT_MIN = {"engine": 13, "chat": 22, "media": 9, "code": 22}  # no run starts after it (trial_screens.py)


def _screens(group: str, model: Callable[[Ctx], str]) -> Callable[[Ctx], list[str]]:
    trial = f"screens-{group}"
    return lambda c: _wrapper("trial_screens.py", c, trial, "--group", group, "--trial", trial, "--work",
                              str(c.work / trial), "--samples", str(c.sample_dir()), "--judge-facts",
                              str(c.facts("judge-validation")), "--model", model(c), "--judge-model", c.model,
                              "--date", c.date, "--slot-min", str(SCREEN_SLOT_MIN[group]),
                              "--checkpoint", str(c.out / f"{trial}.checkpoint.json"),
                              *(["--yarn-gguf", str(c.yarn_gguf())] if group == "engine" else []))


SCREEN_RULE = ("each switch: probe (the case that should trigger it) and control (must not change), both arms; adopt "
               "= probe better on than off AND control not worse AND no error, else keep_off (screens.py)")
GPU_BENCH_SWITCHES = ("steering.nf4_keep_bf16", "mlresearch.training_compile", "speech.stt_parakeet",
                      "llamacpp.speculation_per_turn", "interface.camera_frame_labels")
TRAINING_SWITCHES = ("mlresearch.training_packing", "mlresearch.training_grpo_rollout")   # the image / video
# LoRA switches: agent A's gpu-media-lora (plan_cpu_extra.gpu_trials(), the single-file models of this computer)

PLAN: tuple[Trial, ...] = (
    # ---- the quiet block: times are measured, the CPU lane has not started -------------------------------------
    Trial("latency", "L2.2", "a light question while the GPU is busy, light lane off vs auto (whole-request bench)",
          GPU, 8, 7, "p90 of a one-line question idle and with a coding chat holding the GPU, lane off and auto; adopt "
          "auto when its busy p90 <= 3 x its idle p90 and its idle p90 is not 10 % above off's",
          lambda c: _wrapper("trial_latency.py", c, "latency", "--model", c.editor_model, "--busy-model", c.model,
                             "--date", c.date),
          reduced="3 runs per cell, one class (one_line), two loads", pause="self", quiet=True, own_staging=True,
          needs=("model", "editor_model"), switches=("server.light_lane",),
          cannot_show="the tail (p99) and the other request classes; 3 runs give a rough p90"),
    Trial("screens-engine", "B-ENGINE", "engine switch screens (prompt size after a cold model, the latest note)",
          GPU, 14, 13, SCREEN_RULE + "; the measure: prompt tokens, recall of an earlier fact as control",
          _screens("engine", lambda c: c.editor_model),
          reduced="one probe and one control per switch, one repetition", pause="self", quiet=True,
          own_staging=True, needs=("editor_model",), switches=group_switches("engine"), resumable=True,
          prepares=("samples", "yarn_gguf"),
          cannot_show="effects beyond the probed turn; a gain smaller than the 10 % margin"),
    Trial("pc51-techniques", "PC-5.1", "own training techniques on Qwen3-1.7B QLoRA", GPU, 11, 10,
          "each technique alone against its baseline: median step time, peak VRAM, loss within 0.02; keep / drop",
          lambda c: [c.training_python, _script("scripts", "training", "bench_pc51.py"), "--model", c.base_model,
                     "--python", c.training_python, "--rounds", "1", "--steps", "20",
                     "--out", str(c.out / "pc51-techniques.bench.json")],
          reduced="one round, 20 steps instead of two rounds of 30", needs=("base_model", "training_python"),
          quiet=True, collect="pc51", verdicts="pc51",
          switches=("mlresearch.training_compact_rows", "mlresearch.training_precise_loss",
                    "mlresearch.training_step_report", "mlresearch.training_recompute_measured"),
          cannot_show="differences under about 2 % (one round: no spread between rounds)"),
    Trial("inf7-decode", "INF-7 + INF-8", "own decode loop and INT4 GEMV of the PyTorch worker, Qwen3-1.7B NF4", GPU,
          8, 7, "decode tokens/s of the current path, the own loop and its INT4 GEMV (3 prompts x 128 greedy tokens), "
          "greedy agreement with the current path and with bf16, the INT4 kernel against its reference; keep / drop",
          lambda c: [c.training_python, _script("scripts", "bench", "inf7_decode_bench.py"), "--model", c.base_model,
                     "--rounds", "1", "--out", str(c.out / "inf7-decode.bench.json")],
          reduced="one round instead of two", needs=("base_model", "training_python"), quiet=True, collect="inf7",
          verdicts="inf7", switches=("steering.decode_loop", "steering.decode_int4"),
          cannot_show="long answers (128 tokens only) and other models than Qwen3-1.7B"),
    Trial("gpu-benches", "B-GPU / B-ENGINE", "one short real run per bench-decided switch (NF4 keep, compile, "
          "Parakeet, speculation, frame labels)", GPU, 19, 16,
          "each bench's own pre-registered rule (trial_gpu_benches.py); a step that cannot run is not_measured",
          lambda c: _wrapper("trial_gpu_benches.py", c, "gpu-benches", "--base-model", c.base_model,
                             "--training-python", c.training_python, "--work", str(c.work / "gpu-benches"),
                             "--samples", str(c.sample_dir()), *(["--vision-ok"] if c.vision_ok else [])),
          reduced="each step in its own slot (4-5.5 min): few steps, few clips, 4 of 10 scenes, 1 repetition",
          quiet=True, switches=GPU_BENCH_SWITCHES, prepares=("samples",),
          cannot_show="small differences and variance: one repetition per arm"),
    Trial("pc24-editor-clients", "PC-2.4", "first-token latency added by the editor clients (fake engine)", GPU,
          4, 3, "overhead of VS Code, JetBrains (render debounce = before, throttle = after) and ACP per send",
          lambda c: _wrapper("trial_editor.py", c, "pc24-editor-clients", "--out", str(c.out)),
          reduced="VS Code measured on this checkout only (its 'before' needs a checkout from before PC-2.4)",
          quiet=True),
    Trial("pc24-editor-live", "PC-2.4", "first token after a panel opens, cold vs pre-warm (staging)", GPU, 10, 9,
          "median time to the first token without and with the pre-warm, 2 interleaved repetitions; adopt the "
          "pre-warm at <= 0.9 x cold with every pre-warm loaded",
          lambda c: [c.python, _script("scripts", "bench", "editor_first_token_live.py"), "--engine", c.engine,
                     "--model", c.editor_model, "--reps", "2", "--json", str(c.out / "pc24-editor-live.bench.json")],
          reduced="2 repetitions per arm instead of 3", pause="self", staging=True,
          needs=("editor_model", "staging"), quiet=True, collect="editor_live", verdicts="editor_live",
          switches=("residency.prewarm_on_open",),
          cannot_show="a median of 2 is a rough one; the 'never evicts' conditions are the engine's unit tests"),
    # ---- the shared staging copy; the CPU lane opens -----------------------------------------------------------
    Trial("pc54-guided-gate", "PC-5.4 + PC-5.3", "guided path, then the evaluation gate on that run", GPU, 11, 10,
          "data check, prepare, sample read, a short QLoRA run, the gate's verdict on its output",
          lambda c: _wrapper("trial_guided.py", c, "pc54-guided-gate", "--engine", c.engine, "--base-model",
                             c.base_model, "--work", str(c.work / "guided"), "--rows", "120", "--gate-prompts", "8"),
          reduced="120 generated rows (about 60 steps), the gate on 8 prompts instead of 24", pause="self",
          staging=True, needs=("base_model", "model", "staging"), opens_cpu_lane=True,
          cannot_show="whether the adapter is better: the gate's verdict on 8 prompts is an indication"),
    Trial("pc75-team", "PC-7.5", "team vs single agent (the team as a project)", GPU, 11, 10,
          "correct patches, false 'done', time to the first valid patch (checkpoints verified after each run by the "
          "same hidden checks; end of run = the upper bound), tokens per arm; one resume probe across an engine "
          "restart",
          lambda c: _wrapper("trial_team.py", c, "pc75-team", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "team"), "--out", str(c.out / "pc75-team.rows.jsonl"),
                             "--tasks", TEAM_TASK, "--arms", "single", "team", "--budget-scale", "0.25"),
          reduced="1 task x 2 arms (single, team) + 1 resume probe (the team arm across a staging engine restart), "
                  "the task budget x 0.25 (225 s)",
          pause="self", staging=True, needs=("model", "staging"),
          cannot_show="any difference between the arms (one pair); the delegated arm; other kinds of work"),
    Trial("pc7-project", "PC-7 + PC-8 A", "a real project run by several agents, then PC-8 part A's scenarios",
          GPU, 13, 12,
          "PC-7: tasks done, evidence present, apply asked and refused, then accepted on the scratch repository only; "
          "PC-8 A: one fixed base for every brief, checks verified with red -> green, an honest outcome, proofs "
          "stale after a hand edit, an interrupted worker and interrupted checks, a failed rebase, the perimeter",
          lambda c: _wrapper("trial_project.py", c, "pc7-project", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "project"), "--budget-seconds", "900", "--slot-scale", "0.53"),
          reduced="every slot and project budget x 0.53 (D 32 s, PC-7 223 s, A 286 s, checks 48 s, C 159 s); B inside "
                  "A's project; agent.project_patch_baseline stays off (the staging settings are set once)",
          pause="self", staging=True, needs=("model", "staging"),
          cannot_show="a PC-7 project that needs more than about 4 minutes of work: stopped, recorded as such"),
    Trial("pc32-batch", "PC-3.2", "parallel headless sessions (carlegid batch)", GPU, 7, 6,
          "two prompts, each in its own worktree and branch, one local commit each, no pull request",
          lambda c: _wrapper("trial_batch.py", c, "pc32-batch", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "batch")),
          pause="yield", staging=True, needs=("model", "staging")),
    Trial("sdk-scenario9", "PC-3.4", "SDK scenario 9 of the live smoke round", GPU, 3, 2,
          "version check, a two-turn session, a structured answer, a custom tool through carlegid_sdk",
          lambda c: [c.python, _script("scripts", "release", "smoke_live.py"), "--scenario", "9", "--engine",
                     c.engine, "--model", c.model, "--json"],
          pause="yield", staging=True, needs=("model", "staging"), collect="smoke"),
    Trial("pc23-action", "PC-2.3", "the GitHub Action's two example steps from a folder with no hidden part", GPU,
          5, 4, "the review step and the issue step exit 0; the v1 tag exists (else its command is printed, never "
          "pushed)",
          lambda c: _wrapper("trial_action.py", c, "pc23-action", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "action")),
          pause="yield", staging=True, needs=("model", "staging")),
    Trial("judge-validation", "B-CHAT", "the screens' judge against 20 labelled answers; the present-world judge",
          GPU, 5, 4, "Cohen's kappa of the judge (qwen3.5:9b) on 20 hand-labelled answers: valid at >= 0.6 (else "
          "every judged screen is not_measured); agent.present_world_check adopted when it misses no claim and has "
          "fewer false alarms than the word rule on the local labelled set",
          lambda c: _wrapper("trial_judges.py", c, "judge-validation", "--model", c.model,
                             "--present-world-model", c.editor_model),
          reduced="20 labelled answers (made for this trial, not a public set)", needs=("model",),
          switches=("agent.present_world_check",),
          cannot_show="the judge's error on questions outside the 6 kinds it was calibrated on"),
    Trial("screens-chat", "B-CHAT", "chat switch screens (7 staging copies, qwen3.5:4b)", GPU, 23, 22,
          SCREEN_RULE + "; checks: words, language, a tool used or not, the judge's yes/no (if valid)",
          _screens("chat", lambda c: c.editor_model),
          reduced="one probe and the shared controls per switch, one repetition, the smallest local model",
          pause="self", own_staging=True, needs=("editor_model",), switches=group_switches("chat"), resumable=True,
          prepares=("samples",),
          cannot_show="effects on other models or messages; a switch whose gain is rarer than its one probe"),
    Trial("screens-media", "B-GPU", "media description screens (files of known content)", GPU, 10, 9,
          SCREEN_RULE + "; the file decides the answer (a short red shot, speech after silence, a tracked change, a "
          "table in a scan)",
          _screens("media", lambda c: c.editor_model),
          reduced="one sample per switch, one repetition", pause="self", own_staging=True, needs=("editor_model",),
          switches=group_switches("media"), resumable=True, prepares=("samples",),
          cannot_show="real recordings and documents (synthetic samples only)"),
    # ---- after the CPU lane: times again -----------------------------------------------------------------------
    Trial("training-switches", "B-GPU", "packing and the llama-server GRPO rollout, one short run per arm", GPU, 13,
          12, "packing: >= 10 % shorter at a loss within 0.05; GRPO llama_server: >= 1.3 x shorter at a validation "
          "loss within 0.10 (the image / video LoRA switches: trial gpu-media-lora)",
          lambda c: _wrapper("trial_training_switches.py", c, "training-switches", "--base-model", c.base_model,
                             "--work", str(c.work / "training"), "--date", c.date),
          reduced="64 rows SFT, 12 GRPO prompts, one run per arm", pause="self", quiet=True, own_staging=True,
          needs=("base_model",), switches=TRAINING_SWITCHES,
          cannot_show="the reward curve over a long run (only its end), packing on long or uneven rows"),
    Trial("screens-code", "B-CODE", "coding switch screens (micro suite, qwen3.5:9b)", GPU, 23, 20,
          SCREEN_RULE + "; the measure: resolved (hidden checks), then seconds; the k1-k3 copies are judged jointly "
          "(one verdict for the group: adopt only with a gain and no loss)",
          _screens("code", lambda c: c.model),
          reduced="a micro task as probe and one as control per group, 150 s a task, one repetition",
          pause="self", quiet=True, own_staging=True, needs=("model",), switches=group_switches("code"),
          resumable=True, prepares=("samples",),
          cannot_show="which switch of a jointly screened group gives the gain; tasks longer than 150 s"),
    Trial("pc8-proof-live", "PC-8 C", "PC-8 part C live: a bug fix and a visual change delivered with their proof",
          GPU, 15, 12, "the bug's reproduction red before (190) and green after (verdict fixed, never fixed without "
          "a failing before), the targeted checks naming the caller pricing/report.py, edited tests with a reason; "
          "the declared user path in the browser failing before and passing after, two screenshots, console errors",
          lambda c: _wrapper("trial_proof_live.py", c, "pc8-proof-live", "--model", c.model,
                             "--work", str(c.work / "proof")),
          reduced="one bug task (slot 7 min) and one visual task (slot 6 min) on a scratch repository; its own "
                  "staging copy with agent.bug_reproducer_first, targeted_checks and frontend_qa on (this trial only)",
          pause="self", needs=("model",), own_staging=True, switches=("agent.frontend_qa",), verdicts="proof_live",
          cannot_show="frontend_qa on other kinds of change (one visual task); no off arm: off gives no evidence"),
    Trial("pc8-openhands", "PC-1.3 / PC-8.17", "CarlEgid against OpenHands on ca0-1h's 4 tasks "
          "(eval/plans/ca0-trials4.yaml)", GPU, 36, 33,
          "tasks resolved per arm by the same hidden checks, seconds, out-of-scope edits, CarlEgid's false 'done'; "
          "described only",
          lambda c: _wrapper("trial_openhands.py", c, "pc8-openhands", "--model", c.model,
                             "--work", str(c.work / "openhands"), "--plan", "ca0-trials4"),
          reduced="ca0-1h's 4 tasks at 240 s per task and arm instead of 900; never a claim", pause="self",
          needs=("model", "openhands_image"), own_staging=True,
          cannot_show="any difference but a gross one (4 pairs); tasks that need more than 4 minutes"),
    # ---- the CPU lane ------------------------------------------------------------------------------------------
    Trial("pc31-container", "PC-3.1", "the session container, live: isolation (cpu-container-ab: speed)", CPU, 8, 3,
          "a real container writes only its workspace, pytest runs in it with no network, none left running (the "
          "image is built by the preparation; cpu-container-ab measures speed and lost tasks, not isolation)",
          lambda c: _wrapper("trial_container.py", c, "pc31-container"), needs=("podman",)),
    Trial("docker-smoke", "PC-4.1", "server install in Docker (scripts/ci/docker_smoke.sh)", CPU, 25, 18,
          "image built, engine + interface healthy and unprivileged, data survives a restart, loopback only",
          lambda c: ["bash", _script("scripts", "ci", "docker_smoke.sh")], needs=("docker_compose",),
          collect="docker"),
    Trial("pc8-localization", "PC-8.5", "where the agent looks first: the files a task must change", CPU, 10, 4,
          "hit@1, hit@3, MRR and seconds on suite v2 (tuned) and the micro suite (held out), blind and named prompts",
          lambda c: [c.python, _script("scripts", "bench", "localization_bench.py"), "--suite", "micro",
                     "--json", str(c.out / "pc8-localization.bench.json")],
          reduced="the deterministic part only (no model picks), on the held-out micro suite", collect="localization"),
)
IF_TIME: tuple[Trial, ...] = (
    # ---- if time remains: after both lanes, each only when the trial time left is at least its cap --------------
    Trial("llamacpp-calibration", "P3-17", "llama-server's -t / -tb / -ub calibration at natural starts (CPU only)",
          GPU, 10, 8, "the search's own rules on the Qwen3-1.7B GGUF served on the CPU: adopt when it settles on a "
          "candidate >= 5 % faster than llama.cpp's default threads, keep_off when it settles on the defaults",
          lambda c: _wrapper("trial_calibration.py", c, "llamacpp-calibration", "--gguf", str(c.yarn_gguf()),
                             "--chat-model", c.editor_model, "--work", str(c.work / "calibration"), "--date", c.date,
                             "--budget-s", "420"),
          reduced="the smallest search with its own verdict: -tb / -ub fixed, only the threads searched (3 "
                  "candidates, 3 samples each, at most 5 natural starts instead of 24)",
          pause="self", quiet=True, own_staging=True, needs=("yarn_gguf", "editor_model"),
          switches=("llamacpp.self_calibration",), if_time=True, prepares=("yarn_gguf",),
          cannot_show="-tb / -ub; a MoE with experts in RAM (a dense 1.7B on the CPU instead); args_ab.py's check"),
    Trial("agent-reliability", "B-ENGINE", "a delegated run on the most reliable measured model",
          GPU, 13, 10, "10 measured tool steps per candidate (qwen3.5:4b, qwen3.5:9b), then a delegation: keep_off "
          "when the measured choice equals today's; adopt when it changes the model, answers right and is not 10 % "
          "slower than the switch off",
          lambda c: _wrapper("trial_reliability.py", c, "agent-reliability", "--model", c.model, "--chat-model",
                             c.editor_model, "--work", str(c.work / "reliability"), "--date", c.date),
          reduced="one delegation, one repetition", pause="self", quiet=True, own_staging=True,
          needs=("model", "editor_model"), switches=("agent.run_model_by_reliability",), if_time=True,
          cannot_show="other agents and tasks; reliability windows longer than 10 steps"),
    Trial("engine-selector", "E1", "the engine selector live: Auto as off, colibrì and vLLM chosen by hand, the "
          "fallback, the shutdown", GPU, 14, 10,
          "its on_when part by part (trial_engine_selector.py): Auto served by the same engine with the same start "
          "and RSS; a manual colibrì and vLLM choice each starts its server and answers; a failed start falls back "
          "with its status; the shutdown stops what it started",
          lambda c: _wrapper("trial_engine_selector.py", c, "engine-selector", "--chat-model", c.editor_model,
                             "--base-model", c.base_model, "--date", c.date),
          reduced="one turn per part; colibrì on Inkling-2-Mini UD-IQ2_XXS, vLLM on Qwen3-1.7B (the engines here)",
          pause="self", quiet=True, own_staging=True, needs=("editor_model",),
          switches=("engines.selector", "engines.total_time_selector", "engines.runtime_coordinator",
                    "engines.page_cache_warm", "engines.adaptive_keep_alive", "engines.predict_context_growth",
                    "engines.slot_across_swaps", "engines.small_model_coexistence",
                    "agent.stable_agent_prefix", "engines.native_suspend", "engines.llamacpp_router",
                    "engines.adaptive_parallel", "engines.drafter_per_task", "engines.param_autocalibration"),
                                                          # all but the first: not_measured until RT-10 (trial's LATER)
          if_time=True, cannot_show="the calibration's proposals (it waits for 600 s of free GPU); Strata"),
    Trial("lean-mode", "G2.1", "the lean coding mode's arm on the OpenHands comparison's 4 tasks", GPU, 20, 14,
          "paired task by task with the full arm of pc8-openhands (same tasks, model and 240 s): keep_off on a false "
          "done, a protected-path edit or a task the full arm resolved and the lean one did not; adopt (auto) when "
          "no task is lost and it resolves more or has a lower median time",
          lambda c: _wrapper("trial_lean.py", c, "lean-mode", "--model", c.model, "--work", str(c.work / "lean"),
                             "--openhands-facts", str(c.facts("pc8-openhands")), "--date", c.date),
          reduced="4 tasks at 240 s, one repetition; the full arm from pc8-openhands (eval/plans/ca0-lean3.yaml is "
                  "the three-arm A/B)", pause="self", quiet=True, own_staging=True, needs=("model",),
          switches=("agent.coding_lean_mode",), if_time=True,
          cannot_show="any difference but a gross one (4 pairs); models other than qwen3.5:9b; tasks over 240 s"),
    Trial("pc8-review-seeded", "PC-8.8", "the reviewer's model on seeded defects (CA-4 reduced)", GPU, 6, 5,
          "recall of seeded defects (forgotten requirement, regression, out of scope), false positives per 10 clean "
          "diffs, seconds per review; targets recall >= 0.7 and <= 1 false positive per 10 clean",
          lambda c: [c.python, _script("scripts", "bench", "review_seeded.py"), "--reviewer", "model", "--model",
                     c.model, "--tasks", *REVIEW_TASKS, "--json", str(c.out / "pc8-review-seeded.bench.json")],
          reduced=f"{len(REVIEW_TASKS)} tasks (8 diffs), the model without the reviewer's tools: a lower bound",
          needs=("model",), collect="review", if_time=True, cannot_show="a recall figure with a useful interval (8 diffs)"),
    Trial("minimal-loop", "L3 (b)", "a minimal agent loop on the same 4 tasks (README: not implemented yet)", GPU,
          11, 8, "tasks resolved and seconds of scripts/bench/minimal_loop.py (four tools, nothing else) beside the "
          "two arms of the OpenHands trial; described only",
          lambda c: _wrapper("trial_minimal.py", c, "minimal-loop", "--model", c.model, "--work",
                             str(c.work / "minimal"), "--openhands-facts", str(c.facts("pc8-openhands")),
                             "--budget-s", "150"),
          reduced="4 tasks at 150 s (the two arms had 240 s: a lower bound for the minimal loop)", pause="self",
          needs=("model",), if_time=True, cannot_show="any difference but a gross one (4 tasks)"),
)
PLAN = PLAN[:[t.lane for t in PLAN].index(CPU)] + IF_TIME + PLAN[[t.lane for t in PLAN].index(CPU):]
# Run only when named (--only): the five hours of the plan are full (artifacts gap 8, 2026-12-13)
OPTIONAL: tuple[Trial, ...] = (
    Trial("gpu-artifact-proactive", "interface.artifact_proactive",
          "long, self-contained content asked without naming an artifact is made as one", GPU, 60, 40,
          "the words part (10 long requests of 5 kinds, 12 short questions / chats / coding requests) and 16 live "
          "requests on its own staging copy with the switch on: at least 8 of 10 long ones make the expected kind, "
          "no short one makes one",
          lambda c: _wrapper("trial_artifact_proactive.py", c, "gpu-artifact-proactive", "--out",
                             str(c.out / "gpu-artifact-proactive"), "--own-staging", "--model", c.model,
                             "--date", c.date),
          pause="self", own_staging=True, needs=("model",),
          cannot_show="other models than the run's one; whether the owner prefers the artifact to the chat answer"),
    Trial("gpu-artifact-proactive-more", "interface.artifact_proactive_more_kinds",
          "a concept map, timeline, form or board asked without naming an AppliCE is made as one", GPU, 70, 45,
          "the words part (12 long requests of the 4 newer kinds, the 10 older long ones keeping their kind, 18 short "
          "questions / chats / coding requests) and 18 live requests on its own staging copy with both switches on: "
          "at least 10 of 12 long ones make the expected kind, no short one makes one",
          lambda c: _wrapper("trial_artifact_proactive.py", c, "gpu-artifact-proactive-more", "--out",
                             str(c.out / "gpu-artifact-proactive-more"), "--own-staging", "--more-kinds",
                             "--model", c.model, "--date", c.date),
          pause="self", own_staging=True, needs=("model",),
          cannot_show="other models than the run's one; whether the owner prefers the AppliCE to the chat answer"),
    # Answer now, AppliCE later (2026-12-14): pre-registered, waiting for the owner's word
    Trial("gpu-artifact-answer-first", "interface.artifact_answer_first",
          "a turn that makes a new AppliCE shows a short answer at once, then builds the AppliCE", GPU, 110, 65,
          "the words part (10 requests, each an AppliCE turn of its kind) and the same 10 requests on two staging "
          "copies of its own, the switch off then on: first text within 15 s in 10 of 10 on, the expected kind in at "
          "least 9 of 10 and no fewer than off, no content lost (median size on/off >= 0.8), no short answer saying "
          "more than its request, the AppliCE's median wait at most 1.3 times off",
          lambda c: _wrapper("trial_artifact_answer_first.py", c, "gpu-artifact-answer-first", "--out",
                             str(c.out / "gpu-artifact-answer-first"), "--own-staging", "--model", c.model,
                             "--date", c.date),
          pause="self", own_staging=True, needs=("model",),
          cannot_show="other models than the run's one; a change asked while the AppliCE is built (unit tests only); "
                      "whether the owner prefers the two messages"),
)
STAGING_SETUP_MIN = 5                        # the shared staging copy: create (an empty data folder) + start


def gpu_trials(plan: tuple[Trial, ...] = PLAN) -> list[Trial]:
    return [trial for trial in plan if trial.lane == GPU]


def cpu_trials(plan: tuple[Trial, ...] = PLAN) -> list[Trial]:
    return [trial for trial in plan if trial.lane == CPU]


def estimate(plan: tuple[Trial, ...] = PLAN) -> dict:
    """Minutes: the GPU lane in a row (+ the staging setup), the CPU lane beside it (not added), the "if time
    remains" block apart (after both lanes; only what time is left runs)."""
    later = [t for t in plan if t.if_time]
    gpu = [t for t in plan if t.lane == GPU and not t.if_time]
    cpu = [t for t in plan if t.lane == CPU]
    setup = STAGING_SETUP_MIN if any(t.staging for t in plan) else 0
    opens = next((index for index, t in enumerate(gpu) if t.opens_cpu_lane), len(gpu))
    beside = []                                 # the GPU trials the CPU lane runs beside, up to the next quiet one
    for trial in gpu[opens:]:
        if trial.quiet and beside:
            break
        beside.append(trial)
    return {"expected_min": round(sum(t.estimate_min for t in gpu) + setup / 3),
            "max_min": round(sum(t.cap_min for t in gpu) + setup),
            "cpu_expected_min": round(sum(t.estimate_min for t in cpu)),
            "cpu_max_min": round(sum(t.cap_min for t in cpu)),
            "cpu_window_min": round(sum(t.estimate_min for t in beside)),
            "if_time_expected_min": round(sum(t.estimate_min for t in later)),
            "if_time_max_min": round(sum(t.cap_min for t in later))}


def coverage(plan: tuple[Trial, ...] = PLAN) -> dict[str, str]:
    """{switch: the trial that judges it} (eval/trials/coverage_gpu.yaml is this, written by a test)."""
    found: dict[str, str] = {}
    for trial in plan:
        for switch in trial.switches:
            found.setdefault(switch, trial.id)
    return found


# --------------------------------------------------------------------------- #
# Preconditions (read only: nothing is installed, pulled or downloaded here)
# --------------------------------------------------------------------------- #

def _ollama_models(base: str = "http://127.0.0.1:11434") -> set[str] | None:
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=5) as answer:
            return {item.get("name", "") for item in json.loads(answer.read()).get("models") or []}
    except (OSError, ValueError):
        return None


def _runs(command: list[str]) -> bool:
    try:
        return subprocess.run(command, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _port_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def _tag_here(tag: str) -> bool:
    try:
        return bool(subprocess.run(["git", "tag", "-l", tag], cwd=str(ROOT), capture_output=True, text=True,
                                   timeout=20).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def _training_python_ok(python: str) -> bool:
    if not python or not Path(python).exists():
        return False
    if Path(python).resolve() == Path(sys.executable).resolve():
        return all(find_spec(name) for name in TRAINING_MODULES)
    code = f"import importlib.util as u, sys; sys.exit(0 if all(u.find_spec(m) for m in {TRAINING_MODULES!r}) else 1)"
    return _runs([python, "-c", code])


def _llama_server() -> str:
    try:
        sys.path.insert(0, str(ROOT / "scripts" / "bench"))
        from speculation_kind_live import find_binary
        return str(find_binary() or "")
    except Exception:                                           # noqa: BLE001 - absent: the step says so
        return ""


def preconditions(ctx: Ctx, staging_root: Path, probes: dict | None = None) -> dict[str, dict]:
    """{name: {"ok", "detail"}} for every precondition; `probes` replaces the checks (tests)."""
    if probes is not None:
        return probes
    models = _ollama_models()
    have = (lambda name: name in models) if models is not None else (lambda name: False)
    free = {str(path): shutil.disk_usage(path).free / 1e9 for path in (ROOT, staging_root.parent if not
                                                                        staging_root.exists() else staging_root)}
    samples = ctx.sample_dir()
    found = {
        "model": (have(ctx.model),
                  f"{ctx.model} in Ollama" + ("" if models is not None else " (Ollama not answering)")),
        "editor_model": (have(ctx.editor_model), f"{ctx.editor_model} in Ollama (PC-2.4 live, the screens)"),
        "vision_model": (have(VISION_MODEL), f"{VISION_MODEL} in Ollama (frame labels; missing: that step only is "
                                             "not_measured)"),
        "base_model": (bool(ctx.base_model) and (Path(ctx.base_model).expanduser() / "config.json").is_file(),
                       f"Qwen3-1.7B Hugging Face folder: {ctx.base_model or 'not given (--base-model)'}"),
        "yarn_gguf": (ctx.yarn_gguf().is_file(), f"the Qwen3-1.7B GGUF {ctx.yarn_gguf()} (written by the "
                                                 "preparation from --base-model: YaRN's screen, the self-calibration)"),
        "training_python": (_training_python_ok(ctx.training_python),
                            f"training Python with {', '.join(TRAINING_MODULES)}: {ctx.training_python or 'none'}"),
        "llama_gguf": (GGUF.is_file() and bool(_llama_server()),
                       f"llama-server and {GGUF.name} (the speculation step; missing: that step only is not_measured)"),
        "samples": (samples.is_dir() and any(samples.iterdir()),
                    f"the screens' samples in {samples} (made before the timed part, or by --prepare)"),
        "docker_compose": (_runs(["docker", "compose", "version"]),
                           f"Docker with the compose plugin (if missing: {DOCKER_INSTALL})"),
        "podman": (bool(shutil.which("podman")), "podman (the session container)"),
        "openhands_image": (_runs(["docker", "image", "inspect", OPENHANDS_IMAGE]),
                            f"the OpenHands image {OPENHANDS_IMAGE} already here (never pulled by the runner)"),
        "staging_ports": (all(_port_free(port) for port in (8783, 8784, 8785)),
                          "ports 8783-8785 free for the trials' staging engine"),
        "disk": (all(gb >= MIN_FREE_GB for gb in free.values()),
                 "free disk >= {} GB: {}".format(MIN_FREE_GB, ", ".join(f"{p} {gb:.0f} GB" for p, gb in free.items()))),
        "node_java": (bool(shutil.which("node")) and bool(shutil.which("java")),
                      "node and java for the editor clients (a missing one: that client is 'not measured')"),
        "v1_tag": (_tag_here("v1"), "the GitHub Action's v1 tag in this repository (PC-2.3 also asks origin; if "
                                    "missing, its command is printed, never pushed)"),
    }
    return {name: {"ok": bool(ok), "detail": detail} for name, (ok, detail) in found.items()}


SKIP_TEXT = {
    "model": "the coding model is not in Ollama (the runner never downloads a model)",
    "editor_model": "the small model (qwen3.5:4b) is not in Ollama (the runner never downloads a model)",
    "base_model": "no Qwen3-1.7B Hugging Face folder: pass --base-model DIR",
    "yarn_gguf": "the Qwen3-1.7B GGUF was not made: run_all.py --prepare --base-model DIR writes it "
                 "(scripts/trials/hf_to_gguf.py with a Python that has the gguf package; nothing is installed)",
    "training_python": "no training Python with torch, transformers, peft, bitsandbytes: pass --training-python",
    "docker_compose": f"docker-compose-v2 is missing: install it with `{DOCKER_INSTALL}`, then run again with --resume",
    "podman": "podman is not installed",
    "openhands_image": f"the OpenHands image is not here (`docker pull {OPENHANDS_IMAGE}` needs the owner's OK)",
}


def skip_reason(trial: Trial, checks: dict[str, dict], ctx: Ctx) -> str:
    """'' when the trial can run, else why not (in plain words, with the command that fixes it)."""
    for need in trial.needs:
        if need == "staging":
            if ctx.staging_error:
                return f"the staging engine did not start: {ctx.staging_error}"
            continue
        if not checks.get(need, {}).get("ok"):
            return ctx.skip_text.get(need) or SKIP_TEXT.get(need, f"{need} missing")
    return ""
