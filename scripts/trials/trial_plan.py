"""
The owner's list of trials (2026-12-10), in its fixed order, with each trial's cap, what it checks, how it was
shortened, how it pauses for a chat, its command (an existing script, or a thin wrapper of scripts/trials/ around the
existing code) and how its key numbers are read back. scripts/trials/run_all.py runs it; nothing here runs anything.

GPU lane, one at a time: PC-5.1, PC-5.4 + PC-5.3, PC-7.5, PC-7, then the editor and batch block (PC-2.4 clients,
PC-2.4 live, PC-3.2, SDK scenario 9), then PC-2.3 (its two steps are model turns: on the GPU lane, not beside it),
then PC-8's: the reviewer on seeded defects, part C's live proof (its own staging copy with the three PC-8 C switches
on, so no other trial sees them) and, last, the two-task OpenHands pilot (it starts its own staging copy).
CPU lane, beside the GPU lane from PC-7.5 on (never beside a trial that measures times): PC-3.1, the Docker smoke,
PC-8's localization (no model).
Owner 2026-12-10: every trial, these and the optional ones, fits in 5 hours of trial time (TOTAL_CAP_MIN).
"""

from __future__ import annotations

import json
import os
import re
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
ROOT = HERE.parents[1]
GPU, CPU = "gpu", "cpu"
MIN_FREE_GB = 20
TRAINING_MODULES = ("torch", "transformers", "peft", "bitsandbytes")
DOCKER_INSTALL = "sudo apt install docker-compose-v2"
OPENHANDS_IMAGE = "ghcr.io/openhands/agent-canvas:1.46.0"      # eval/plans/ca0-pilot2.yaml frozen.openhands_image
TOTAL_CAP_MIN = 300                                           # the owner's 5 hours: the GPU lane's caps + optional
REVIEW_TASKS = ("01_invoice_rounding", "19_js_double_discount", "27_rust_roman")
SKIPPED_BY_OWNER = (
    ("PC-2.1.D cloud step A/B", "the owner skipped it (2026-12-10): not in this plan"),
    ("PC-3.1 A/B container vs bubblewrap (about 1 h)", "not in this plan: only the live container check runs here"),
    ("PC-5.3 gate as a separate trial", "not needed: the gate runs inside trial 2, on that run's output"))
PENDING_LATER = (
    ("PC-1.3 full OpenHands comparison (ca0-1h, 4 tasks)", "later: only its 2-task pilot is in this plan"),
    ("PC-3.3 SSH on the second PC", "pending, later (owner 2026-12-10)"),
    ("PC-2.1.D cloud step", "pending, later: skipped in this plan (owner 2026-12-10)"))


@dataclass
class Ctx:
    """What the commands need: folders, Pythons, models and, once started, the staging engine."""
    out: Path                                   # data/trials/<date>
    work: Path                                  # scratch repositories, in a folder with no hidden part
    python: str = sys.executable
    training_python: str = ""
    base_model: str = ""
    model: str = "qwen3.5:9b"
    editor_model: str = "qwen3.5:4b"
    engine: str = ""                            # the staging engine's URL, once it runs
    staging_env: dict = field(default_factory=dict)
    staging_error: str = ""

    def env(self, engine: bool) -> dict:
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        cli = str(ROOT / "integrations" / "cli")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [cli, env.get("PYTHONPATH", "")]))
        if engine:
            env.update(self.staging_env)
        return env

    def facts(self, trial: str) -> Path:
        return self.out / f"{trial}.facts.json"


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
    staging: bool = False                       # needs the staging engine
    needs: tuple[str, ...] = ()                 # preconditions (PRECONDITIONS names) without which it is skipped
    quiet: bool = False                         # measures times: the CPU lane must be over first
    opens_cpu_lane: bool = False                # the CPU lane starts beside this trial
    collect: str = "facts"                      # how the key numbers are read (COLLECTORS)
    own_staging: bool = False                   # starts its own staging copy: the runner's is stopped before it


def _script(*parts: str) -> str:
    return str(ROOT.joinpath(*parts))


def _wrapper(name: str, ctx: Ctx, trial: str, *extra: str) -> list[str]:
    return [ctx.python, _script("scripts", "trials", name), "--facts", str(ctx.facts(trial)), *extra]


PLAN: tuple[Trial, ...] = (
    Trial("pc51-techniques", "PC-5.1", "own training techniques on Qwen3-1.7B QLoRA", GPU, 25, 15,
          "each technique alone against its baseline: median step time, peak VRAM, loss within 0.02; keep / drop",
          lambda c: [c.training_python, _script("scripts", "training", "bench_pc51.py"), "--model", c.base_model,
                     "--python", c.training_python, "--rounds", "1",
                     "--out", str(c.out / "pc51-techniques.bench.json")],
          reduced="one round instead of two", needs=("base_model", "training_python"), quiet=True,
          collect="pc51"),
    Trial("pc54-guided-gate", "PC-5.4 + PC-5.3", "guided path, then the evaluation gate on that run", GPU, 45, 30,
          "data check, prepare, sample read, a QLoRA run of about 100 steps, the gate's verdict on its output",
          lambda c: _wrapper("trial_guided.py", c, "pc54-guided-gate", "--engine", c.engine, "--base-model",
                             c.base_model, "--work", str(c.work / "guided"), "--gate-prompts", "16"),
          reduced="a small generated dataset (200 rows), about 100 steps, the gate on 16 prompts instead of 24",
          pause="self", staging=True, needs=("base_model", "model", "staging")),
    Trial("pc75-team", "PC-7.5", "team vs single agent (the team as a project)", GPU, 65, 44,
          "correct patches, false 'done', time to the first valid patch (checkpoints verified after each run by the "
          "same hidden checks; end of run = the upper bound), tokens per arm; one resume probe across an engine "
          "restart",
          lambda c: _wrapper("trial_team.py", c, "pc75-team", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "team"), "--out", str(c.out / "pc75-team.rows.jsonl")),
          reduced="2 tasks x 3 arms + 1 resume probe (the team arm: a staging engine restart, then resume), every "
                  "task budget halved, at most 6 checkpoints a run",
          pause="self", staging=True, needs=("model", "staging"), opens_cpu_lane=True),
    Trial("pc7-project", "PC-7 + PC-8 A", "a real project run by several agents, then PC-8 part A's scenarios",
          GPU, 25, 20,
          "PC-7: tasks done, evidence present, apply asked and refused, then accepted on the scratch repository only; "
          "PC-8 A: one fixed base for every brief, checks verified with red -> green, an honest outcome, proofs "
          "stale after a hand edit, an interrupted worker and interrupted checks, a failed rebase, the perimeter",
          lambda c: _wrapper("trial_project.py", c, "pc7-project", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "project"), "--budget-seconds", "900"),
          reduced="each part within a slot of working time (D 1, PC-7 7, A with B 9 + 1.5 for its checks, C 5 min: "
                  "the PC-7 part may be stopped before its 900 s budget); B inside A's project; "
                  "C asserts the plain apply refusal on the conflict (after the failed rerun the checks may verify "
                  "the earlier task's change alone); agent.project_patch_baseline stays off (the staging settings are "
                  "set once, not per trial)",
          pause="self", staging=True, needs=("model", "staging")),
    Trial("pc24-editor-clients", "PC-2.4", "first-token latency added by the editor clients (fake engine)", GPU,
          5, 4, "overhead of VS Code, JetBrains (render debounce = before, throttle = after) and ACP per send",
          lambda c: _wrapper("trial_editor.py", c, "pc24-editor-clients", "--out", str(c.out)),
          reduced="VS Code measured on this checkout only (its 'before' needs a checkout from before PC-2.4)",
          quiet=True),
    Trial("pc24-editor-live", "PC-2.4", "first token after a panel opens, cold vs pre-warm (staging)", GPU, 20, 18,
          "median time to the first token without and with the pre-warm, 3 interleaved repetitions",
          lambda c: [c.python, _script("scripts", "bench", "editor_first_token_live.py"), "--engine", c.engine,
                     "--model", c.editor_model, "--json", str(c.out / "pc24-editor-live.bench.json")],
          pause="self", staging=True, needs=("editor_model", "staging"), quiet=True, collect="editor_live"),
    Trial("pc32-batch", "PC-3.2", "parallel headless sessions (carlegid batch)", GPU, 15, 10,
          "two prompts, each in its own worktree and branch, one local commit each, no pull request",
          lambda c: _wrapper("trial_batch.py", c, "pc32-batch", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "batch")),
          pause="yield", staging=True, needs=("model", "staging")),
    Trial("sdk-scenario9", "PC-3.4", "SDK scenario 9 of the live smoke round", GPU, 5, 3,
          "version check, a two-turn session, a structured answer, a custom tool through carlegid_sdk",
          lambda c: [c.python, _script("scripts", "release", "smoke_live.py"), "--scenario", "9", "--engine",
                     c.engine, "--model", c.model, "--json"],
          pause="yield", staging=True, needs=("model", "staging"), collect="smoke"),
    Trial("pc23-action", "PC-2.3", "the GitHub Action's two example steps from a folder with no hidden part", GPU,
          8, 4, "the review step and the issue step exit 0; the v1 tag exists (else its command is printed, never "
          "pushed)",
          lambda c: _wrapper("trial_action.py", c, "pc23-action", "--engine", c.engine, "--model", c.model,
                             "--work", str(c.work / "action")),
          pause="yield", staging=True, needs=("model", "staging")),
    Trial("pc8-review-seeded", "PC-8.8", "the reviewer's model on seeded defects (CA-4 reduced)", GPU, 12, 9,
          "recall of seeded defects (forgotten requirement, regression, out of scope), false positives per 10 clean "
          "diffs, seconds per review; targets recall >= 0.7 and <= 1 false positive per 10 clean",
          lambda c: [c.python, _script("scripts", "bench", "review_seeded.py"), "--reviewer", "model", "--model",
                     c.model, "--tasks", *REVIEW_TASKS, "--json", str(c.out / "pc8-review-seeded.bench.json")],
          reduced=f"{len(REVIEW_TASKS)} tasks (12 diffs), the model without the reviewer's tools: a lower bound",
          needs=("model",), collect="review"),
    Trial("pc8-proof-live", "PC-8 C", "PC-8 part C live: a bug fix and a visual change delivered with their proof",
          GPU, 15, 12, "the bug's reproduction red before (190) and green after (verdict fixed, never fixed without "
          "a failing before), the targeted checks naming the caller pricing/report.py, edited tests with a reason; "
          "the declared user path in the browser failing before and passing after, two screenshots, console errors",
          lambda c: _wrapper("trial_proof_live.py", c, "pc8-proof-live", "--model", c.model,
                             "--work", str(c.work / "proof")),
          reduced="one bug task (slot 7 min) and one visual task (slot 6 min) on a scratch repository; its own "
                  "staging copy with agent.bug_reproducer_first, targeted_checks and frontend_qa on (this trial only)",
          pause="self", needs=("model",), own_staging=True),
    Trial("pc8-openhands-pilot", "PC-8.17", "CarlEgid against OpenHands on 2 tasks (eval/plans/ca0-pilot2.yaml)",
          GPU, 35, 33, "tasks resolved per arm by the same hidden checks, seconds, out-of-scope edits, CarlEgid's "
          "false 'done'; described only",
          lambda c: _wrapper("trial_openhands.py", c, "pc8-openhands-pilot", "--model", c.model,
                             "--work", str(c.work / "openhands")),
          reduced="2 of ca0-1h's 4 tasks, 420 s each; a pilot, never a claim", pause="self",
          needs=("model", "openhands_image"), own_staging=True),
    Trial("pc31-container", "PC-3.1", "the session container, live", CPU, 15, 8,
          "python:3.12-slim pulled, pytest added, a real container writes only its workspace, none left running",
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
# Run only when named with --only (never in the default run); each fits beside the plan's maximum within 5 hours
OPTIONAL: tuple[Trial, ...] = (
    Trial("inf7-decode", "INF-7 + INF-8", "own decode loop and INT4 GEMV of the PyTorch worker, Qwen3-1.7B NF4", GPU,
          15, 6, "decode tokens/s of the current path, the own loop and its INT4 GEMV (3 prompts x 128 greedy tokens), "
          "greedy agreement with the current path and with bf16, the INT4 kernel against its reference; keep / drop",
          lambda c: [c.training_python, _script("scripts", "bench", "inf7_decode_bench.py"), "--model", c.base_model,
                     "--out", str(c.out / "inf7-decode.bench.json")],
          needs=("base_model", "training_python"), quiet=True, collect="inf7"),
)
STAGING_SETUP_MIN = 10


def gpu_trials() -> list[Trial]:
    return [trial for trial in PLAN if trial.lane == GPU]


def cpu_trials() -> list[Trial]:
    return [trial for trial in PLAN if trial.lane == CPU]


def estimate(plan: tuple[Trial, ...] = PLAN) -> dict:
    """Minutes: the GPU lane in a row (+ the staging setup), the CPU lane beside it (not added)."""
    gpu = [t for t in plan if t.lane == GPU]
    cpu = [t for t in plan if t.lane == CPU]
    setup = STAGING_SETUP_MIN if any(t.staging for t in plan) else 0
    return {"expected_min": round(sum(t.estimate_min for t in gpu) + setup / 3),
            "max_min": round(sum(t.cap_min for t in gpu) + setup),
            "cpu_expected_min": round(sum(t.estimate_min for t in cpu)),
            "cpu_max_min": round(sum(t.cap_min for t in cpu))}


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


def preconditions(ctx: Ctx, staging_root: Path, probes: dict | None = None) -> dict[str, dict]:
    """{name: {"ok", "detail"}} for every precondition; `probes` replaces the checks (tests)."""
    if probes is not None:
        return probes
    models = _ollama_models()
    have = (lambda name: name in models) if models is not None else (lambda name: False)
    free = {str(path): shutil.disk_usage(path).free / 1e9 for path in (ROOT, staging_root.parent if not
                                                                        staging_root.exists() else staging_root)}
    found = {
        "model": (have(ctx.model),
                  f"{ctx.model} in Ollama" + ("" if models is not None else " (Ollama not answering)")),
        "editor_model": (have(ctx.editor_model), f"{ctx.editor_model} in Ollama (PC-2.4 live)"),
        "base_model": (bool(ctx.base_model) and (Path(ctx.base_model).expanduser() / "config.json").is_file(),
                       f"Qwen3-1.7B Hugging Face folder: {ctx.base_model or 'not given (--base-model)'}"),
        "training_python": (_training_python_ok(ctx.training_python),
                            f"training Python with {', '.join(TRAINING_MODULES)}: {ctx.training_python or 'none'}"),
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
    "editor_model": "the editor model is not in Ollama (the runner never downloads a model)",
    "base_model": "no Qwen3-1.7B Hugging Face folder: pass --base-model DIR",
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
            return SKIP_TEXT.get(need, f"{need} missing")
    return ""


# --------------------------------------------------------------------------- #
# Key numbers, read back after a trial
# --------------------------------------------------------------------------- #

def _read_json(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def collect_facts(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    facts = _read_json(ctx.facts(trial.id)) or {}
    status = facts.get("status") or ("passed" if exit_code == 0 else "failed")
    return {"status": status, "numbers": facts.get("numbers") or {}, "text": facts.get("text") or ""}


def collect_pc51(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "pc51-techniques.bench.json") or {}
    lines = found.get("lines") or []
    verdicts = {f"{line['backend']}/{line['technique']}": line.get("verdict") or "baseline" for line in lines}
    numbers = {"verdicts": verdicts, "step_s": {f"{l['backend']}/{l['technique']}": l.get("step_s") for l in lines}}
    ran = bool(lines) and all(line.get("runs") for line in lines)
    errors = [name for name, verdict in verdicts.items() if verdict == "error"]
    text = ("verdicts: " + ", ".join(f"{k} {v}" for k, v in verdicts.items() if v != "baseline")) if lines else \
        "no table written"
    return {"status": "passed" if exit_code == 0 and ran and not errors else "failed", "numbers": numbers,
            "text": text}


def collect_editor_live(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    summary = (_read_json(ctx.out / "pc24-editor-live.bench.json") or {}).get("summary") or {}
    cold, warm = (summary.get(arm, {}).get("median_ttft_s") for arm in ("cold", "prewarm"))
    text = f"median first token: cold {cold} s, pre-warm {warm} s" if cold is not None else "no rows"
    return {"status": "passed" if exit_code == 0 and cold is not None and warm is not None else "failed",
            "numbers": {"cold_median_ttft_s": cold, "prewarm_median_ttft_s": warm}, "text": text}


def collect_smoke(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    start = log.rfind('{\n  "engine"')
    try:
        found = json.JSONDecoder().raw_decode(log[start:])[0] if start >= 0 else {}
    except ValueError:
        found = {}
    results = found.get("results") or []
    statuses = {str(r.get("number", r.get("scenario", "?"))): r.get("status") for r in results}
    passed = exit_code == 0 and found.get("ok") and "PASS" in statuses.values()     # a SKIP alone proves nothing
    return {"status": "passed" if passed else "failed",
            "numbers": {"scenarios": statuses}, "text": f"scenario 9: {', '.join(statuses.values()) or 'no result'}"}


def collect_docker(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    found = re.findall(r"== (PASSED|FAILED) in (\d+) s", log)
    seconds = int(found[-1][1]) if found else None
    return {"status": "passed" if exit_code == 0 else "failed", "numbers": {"seconds": seconds},
            "text": f"docker_smoke.sh {found[-1][0] if found else 'ended'}" + (f" in {seconds} s" if seconds else "")}


def collect_inf7(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "inf7-decode.bench.json") or {}
    verdicts = found.get("verdicts") or {}
    rates = {arm: (row or {}).get("median_tok_s") for arm, row in (found.get("arms") or {}).items()}
    text = ("decode tokens/s " + ", ".join(f"{arm} {rate}" for arm, rate in rates.items()) + "; verdicts "
            + ", ".join(f"{item} {verdict}" for item, verdict in verdicts.items())) if verdicts else "no result written"
    return {"status": "passed" if exit_code == 0 and verdicts and "ERROR" not in verdicts.values() else "failed",
            "numbers": {"tok_s": rates, "agreement": found.get("agreement") or {}, "verdicts": verdicts},
            "text": text}


def collect_review(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    summary = (_read_json(ctx.out / "pc8-review-seeded.bench.json") or {}).get("summary") or {}
    recall, fp = summary.get("recall"), summary.get("fp_per_10_clean")
    text = (f"recall {recall} ({summary.get('found')}/{summary.get('seeds')}), {fp} false positives per 10 clean, "
            f"p50 {(summary.get('review_seconds') or {}).get('p50')} s a review") if summary else "no result written"
    return {"status": "passed" if exit_code == 0 and summary else "failed",
            "numbers": {"recall": recall, "fp_per_10_clean": fp, "by_kind": summary.get("by_kind"),
                        "targets_met": (summary.get("targets") or {}).get("met")}, "text": text}


def collect_localization(trial: Trial, ctx: Ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "pc8-localization.bench.json") or {}
    summary = found.get("summary") or {}
    return {"status": "passed" if exit_code == 0 and summary else "failed", "numbers": {"summary": summary},
            "text": ("summary: " + json.dumps(summary)[:300]) if summary else "no result written"}


COLLECTORS = {"facts": collect_facts, "pc51": collect_pc51, "editor_live": collect_editor_live, "inf7": collect_inf7,
              "smoke": collect_smoke, "docker": collect_docker, "review": collect_review,
              "localization": collect_localization}
