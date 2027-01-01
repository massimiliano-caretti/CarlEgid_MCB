"""
FEAT-17 / PC-5.2: a run over several processes: every GPU of this computer (DDP or FSDP, through torchrun) or several
computers (DDP, one torchrun node on each). Opt-in: the Training page's Devices choice (the run's `devices` and
`strategy` arguments), else mlresearch.training_gpus (1 = one GPU as before; N = up to N GPUs; 0 = every usable one)
and mlresearch.training_strategy (auto = DDP | ddp | fsdp). The rules shared with the engine are the training core's
(engine/llm/training: launcher.py, devices.py).

DDP: every process trains its share of each batch on its own GPU and the gradients are averaged at every step, so the
result is the run of one GPU with an N times larger batch: the plan divides the gradient accumulation by N to keep the
effective batch. FSDP (one computer): the same, with the weights sharded over the GPUs (LoRA on a 16-bit base only;
otherwise DDP, said in the plan's notes). Several computers: DDP over gloo, the world every process of every computer.
Only rank 0 reads and writes the run's files (progress, checkpoints' records, metrics, the adapter) and decides
pause / stop / caps (the StepGuard); its decision reaches the other ranks at the same step (a broadcast), so they stop
together, after the same checkpoint. Each rank keeps only its own random-number state in a checkpoint (the trainer's
rng_state_<rank>.pth, for an exact resume). torchrun reports a failure for any non-zero exit, so rank 0 writes its exit
code to <run>/worker_exit.json and every rank exits 0; the supervisor's launcher reads it.

Pure (the plan and the tests): choose(...), arrange(...); in the training Python: world, rank, local_rank, main,
device_index, Follower, agree, finish, trainer_arguments, sharded, report. join(...): the other computer's node.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine.llm.training import devices as device_rules
from engine.llm.training.launcher import (DDP, EXIT_FILE, FSDP, GLOO, STRATEGIES, Launched, command,  # noqa: F401
                                          layout_of, world_of)

USABLE_SHARE = 0.90
FSDP_OBJECTIVES = ("sft", "cpt")


# --------------------------------------------------------------------------- #
# The plan (pure)
# --------------------------------------------------------------------------- #

def choose(plan: Any, hardware: Any, wanted: int, own_accumulation: bool = False) -> None:
    """The GPUs the run uses: up to `wanted` (0 = all) of the computer's GPUs where the plan's memory fits; one GPU
    (the plan of before) unless at least two fit. own_accumulation: the owner's gradient accumulation is kept (the
    effective batch then grows N times).
    plan.devices: the GPUs' positions in hardware.gpus (PCI bus order, lora_hardware), set only on a computer with
    several GPUs: the one the plan was sized on (the most free memory) for one GPU, the chosen ones for several; the
    launcher shows the worker only them and the engine checks the VRAM of each (engine/llm/training/launcher.py)."""
    if not getattr(plan, "ok", False) or plan.device != "cuda":
        return
    every = list(getattr(hardware, "gpus", None) or [])
    if len(every) > 1:                                # one GPU: the one the plan's budget was read on (best_gpu)
        plan.devices = [max(range(len(every)), key=lambda index: every[index].free_mb)]
    if wanted == 1:
        return
    gpus = [index for index, gpu in enumerate(every) if gpu.free_mb * USABLE_SHARE >= plan.estimated_mb]
    count = len(gpus) if wanted <= 0 else min(wanted, len(gpus))
    notes = list(getattr(plan, "notes", []))
    if count < 2:
        if len(every) > 1:
            notes.append("several GPUs, but the plan's memory fits on fewer than two: one GPU")
            plan.notes = notes
        return
    if plan.backend == "unsloth":
        notes.append("the unsloth backend trains on one GPU here: one GPU")
        plan.notes = notes
        return
    plan.devices = sorted(sorted(gpus, key=lambda index: -every[index].free_mb)[:count])   # the roomiest ones
    plan.world_size = count
    if not own_accumulation:
        plan.grad_accum = max(1, math.ceil(plan.grad_accum / count))
    notes.append(f"{count} GPUs in data parallel (DDP): each trains its share of every batch, the gradients averaged; "
                 f"{plan.batch_size} x {plan.grad_accum} per GPU, {plan.batch_size * plan.grad_accum * count} "
                 "examples per step")
    plan.notes = notes


def _fsdp_refusal(plan: Any, hyper: dict) -> str:
    """Why FSDP cannot shard this run here ("" = it can): LoRA on a 16-bit base, SFT or CPT, the plain loaders."""
    if plan.method != "lora":
        return f"{plan.method} keeps DDP (FSDP shards a 16-bit base here, not a quantised one or a full fine-tuning)"
    if hyper.get("lora_init"):
        return f"lora_init {hyper['lora_init']} keeps DDP (its conversion reads the whole adapter on one process)"
    if (hyper.get("objective") or "sft") not in FSDP_OBJECTIVES:
        return f"the {hyper['objective']} objective keeps DDP (its reference pass is not sharded here)"
    if plan.backend in ("unsloth", "carlegid_triton") or getattr(plan, "compile", False):
        return "this backend keeps DDP (its kernels patch whole layers)"
    return ""


def wanted_gpus(options: Any) -> int:
    """The GPUs a run asks for: the Devices choice (this_gpu = 1, all_gpus / machines = every usable one), else the
    mlresearch.training_gpus setting as before."""
    mode = device_rules.mode_of(getattr(options, "devices", ""))
    return {device_rules.THIS_GPU: 1, device_rules.ALL_GPUS: 0, device_rules.MACHINES: 0}.get(
        mode, int(getattr(options, "gpus", 1)))


def _settings_of(options: Any) -> SimpleNamespace:
    """TrainingOptions under the settings' names the training core reads (devices.py)."""
    return SimpleNamespace(training_machines=getattr(options, "machines", None) or [],
                           training_this_machine=getattr(options, "this_machine", 0),
                           training_strategy=getattr(options, "strategy", ""),
                           training_gpus=getattr(options, "gpus", 1))


def arrange(plan: Any, hardware: Any, options: Any, hyper: dict) -> None:
    """choose() and the layout of the run (plan.distributed, not a field: the job carries it only when it is not the
    run of before): FSDP on this computer when asked and possible, or one node of several computers."""
    own = "gradient_accumulation" in hyper
    mode = device_rules.mode_of(getattr(options, "devices", ""))
    if mode == device_rules.MACHINES:
        return _several(plan, hardware, options, own)
    choose(plan, hardware, wanted_gpus(options), own)
    strategy = device_rules.strategy_of(getattr(options, "strategy", "")) or DDP
    if getattr(plan, "world_size", 1) < 2 or strategy != FSDP:
        return
    refusal = _fsdp_refusal(plan, hyper)
    if refusal:
        plan.notes = [*plan.notes, f"FSDP asked: {refusal}"]
        return
    layout = device_rules.layout_for(device_rules.ALL_GPUS, FSDP, _settings_of(options), plan.world_size)
    plan.distributed = layout.to_dict()
    plan.notes = [*plan.notes[:-1], plan.notes[-1].replace("in data parallel (DDP)", "sharded (FSDP)") +
                  "; the weights, gradients and optimizer state split over the GPUs"]


def _several(plan: Any, hardware: Any, options: Any, own: bool) -> None:
    """One node of a run over several computers: this computer's usable GPUs (one process on the CPU), the world
    every process of every computer, the accumulation divided by it."""
    ml = _settings_of(options)
    refusal = device_rules.several_refusal(ml)
    if refusal or not getattr(plan, "ok", False):
        plan.ok, plan.reason = False, plan.reason or f"several computers: {refusal}"
        return
    if plan.backend == "unsloth":
        plan.ok, plan.reason = False, "several computers: the unsloth backend trains on one process"
        return
    local = 1
    if plan.device == "cuda":
        choose(plan, hardware, 0, True)                   # every usable GPU here, the accumulation divided below
        local = max(1, int(getattr(plan, "world_size", 1)))
        plan.devices = plan.devices or [0]               # the VRAM checks read this computer's own GPUs only
    layout = device_rules.layout_for(device_rules.MACHINES, DDP, ml, local)
    plan.world_size = layout.world
    if not own:
        plan.grad_accum = max(1, math.ceil(plan.grad_accum / layout.world))
    plan.distributed = layout.to_dict()
    plan.notes = [*plan.notes, f"{layout.nodes} computers, {layout.world} processes in data parallel (DDP over gloo), "
                  f"this one node {layout.node_rank} with {local}; the rendezvous {layout.master_addr}:"
                  f"{layout.master_port}; {plan.batch_size} x {plan.grad_accum} per process, "
                  f"{plan.batch_size * plan.grad_accum * layout.world} examples per step"]


def job_fields(plan: Any) -> dict:
    """What the job carries beside the plan: the layout only when it is not the run of before."""
    layout = getattr(plan, "distributed", None)
    return {"distributed": dict(layout)} if layout else {}


# --------------------------------------------------------------------------- #
# In the training Python
# --------------------------------------------------------------------------- #

def world() -> int:
    return int(os.environ.get("WORLD_SIZE", "1") or 1)


def rank() -> int:
    return int(os.environ.get("RANK", "0") or 0)


def local_rank() -> int:
    return int(os.environ.get("LOCAL_RANK", "0") or 0)


def main() -> bool:
    return rank() == 0


def device_index() -> int:
    """The GPU of this process (0 with one GPU)."""
    return local_rank() if world() > 1 else 0


def sharded(job: dict) -> bool:
    layout = layout_of(job)
    return layout is not None and layout.strategy == FSDP and world() > 1


def trainer_arguments(plan: dict, job: dict, distributed: bool) -> dict:
    """The TrainingArguments of a run over several processes ({} for one): DDP as FEAT-17's, gloo on the CPU, on
    Windows and between computers; FSDP: the decoder layers wrapped and sharded, a whole state dict saved by rank 0."""
    if not distributed:
        return {}
    layout = layout_of(job)
    backend = (layout.backend if layout else "") or (GLOO if plan["device"] == "cpu" or os.name == "nt" else "")
    found: dict[str, Any] = {"ddp_find_unused_parameters": False,
                             "gradient_checkpointing_kwargs": {"use_reentrant": False},
                             **({"ddp_backend": backend} if backend else {})}
    if layout is not None and layout.strategy == FSDP:
        found.update(fsdp_options(_transformers_major()))
    return found


def _transformers_major() -> int:
    try:
        import transformers

        return int(str(transformers.__version__).split(".")[0])
    except (ImportError, ValueError):
        return 0


def fsdp_options(major: int) -> dict:
    """FSDP for the installed transformers: FSDP2 (fsdp=True, its default) from 5, the legacy option string with FSDP1
    before; the decoder layers wrapped (the model's _no_split_modules), a whole state dict gathered for rank 0."""
    if major >= 5:
        return {"fsdp": True, "fsdp_config": {"version": 2, "reshard_after_forward": True,
                                              "state_dict_type": "FULL_STATE_DICT"}}
    return {"fsdp": "full_shard auto_wrap", "fsdp_config": {"use_orig_params": True, "sync_module_states": True,
                                                            "state_dict_type": "FULL_STATE_DICT"}}


def report(steps: int, tokens: int) -> None:
    """Each process says what it trained (the run's log): every rank steps, only rank 0 writes the run's files."""
    if world() > 1:
        print(f"rank {rank()}/{world()}: {steps} optimizer steps, {tokens} tokens", flush=True)


class Follower:
    """The StepGuard of a rank other than 0: no file, no decision of its own (rank 0's reaches it by agree())."""

    def __init__(self):
        from engine.domains.science.mlresearch.training.step_guard import GO

        self._go = GO
        self.tokens = 0

    def request(self, reason: str) -> None:
        pass

    def step(self, step: int, tokens: int = 0, loss: float | None = None):
        self.tokens += int(tokens or 0)
        return self._go

    def checkpoint_saved(self):
        return self._go

    def record_exit(self, decision: Any) -> int:
        return 0


def agree(flag: bool, torch: Any) -> bool:
    """Rank 0's flag on every rank (one broadcast); the flag itself with one process."""
    if world() <= 1 or not torch.distributed.is_available() or not torch.distributed.is_initialized():
        return flag
    backend = torch.distributed.get_backend()
    device = f"cuda:{local_rank()}" if backend == "nccl" else "cpu"
    value = torch.tensor([1 if flag else 0], dtype=torch.int32, device=device)
    torch.distributed.broadcast(value, src=0)
    return bool(int(value.item()))


def finish(run_dir: Path, code: int) -> int:
    """With several processes: rank 0 writes its exit code for the launcher and every rank exits 0."""
    if world() <= 1:
        return code
    if main():
        path = Path(run_dir) / EXIT_FILE
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(json.dumps({"code": int(code)}), encoding="utf-8")
        temporary.replace(path)
    return 0


def run_worker(job_file: str, checkpoint: str | None) -> int:
    """train_lora.py --worker: the worker, then finish() (FEAT-17)."""
    from lora_worker import worker

    code = worker(Path(job_file), Path(checkpoint) if checkpoint else None)
    return finish(Path(json.loads(Path(job_file).read_text(encoding="utf-8"))["out_dir"]), code)


# --------------------------------------------------------------------------- #
# The command line, and the other computer's node
# --------------------------------------------------------------------------- #

def add_arguments(parser: Any) -> None:
    """train_lora.py's PC-5.2 options (absent: the settings decide, the command of before)."""
    parser.add_argument("--devices", choices=device_rules.MODES, help="this_gpu | all_gpus | machines (default: "
                        "mlresearch.training_gpus; machines: mlresearch.training_machines)")
    parser.add_argument("--strategy", choices=STRATEGIES, help="all_gpus: ddp (a whole copy per GPU) or fsdp (the "
                        "weights sharded); default mlresearch.training_strategy")
    parser.add_argument("--join", metavar="PLAN_JSON", help="several computers: run THIS computer's node of the run "
                        "whose plan.json (copied from the first computer) is given; --base-model / --data: the same "
                        "folders on this computer, --out: where its own node keeps its random-number states")
    parser.add_argument("--node-rank", type=int, help="--join: this computer's position in mlresearch.training_"
                        "machines (default: mlresearch.training_this_machine)")


def _node_job(args: Any, job: dict, settings: Any) -> tuple[dict | None, str]:
    """The first computer's job made this computer's: its folders, its position; (None, why) when it cannot run."""
    layout = layout_of(job)
    if layout is None or not layout.several_computers:
        return None, "not the plan of a run over several computers (Devices: Several computers)"
    ml = getattr(settings, "mlresearch", None)
    this = args.node_rank if args.node_rank is not None else int(getattr(ml, "training_this_machine", 0) or 0)
    if not 0 < this < layout.nodes:
        return None, (f"this computer's position is {this}: the first computer (0) starts the run itself; set "
                      f"mlresearch.training_this_machine (or --node-rank) to 1-{layout.nodes - 1}")
    base = Path(args.base_model or job.get("base_model") or "").expanduser()
    data = Path(args.data if args.data and args.data != str(DEFAULT_DATA) else job.get("data_dir") or "").expanduser()
    if not (base / "config.json").is_file() or not (data / "train.jsonl").is_file():
        return None, (f"the same base model folder ({base}) and data folder ({data}) are needed on this computer: "
                      "copy them and pass --base-model / --data")
    from engine.domains.science.mlresearch.training import run_record

    out = Path(args.out).expanduser() if args.out else \
        run_record.runs_root(settings) / f"{Path(job.get('out_dir') or 'run').name}-node{this}"
    out.mkdir(parents=True, exist_ok=True)
    node = {**job, "base_model": str(base.resolve()), "data_dir": str(data.resolve()), "out_dir": str(out.resolve()),
            "distributed": {**job["distributed"], "node_rank": this}}
    return node, ""


def join(args: Any, settings: Any, detect_env: Any) -> int:
    """train_lora.py --join: this computer's node of a run over several computers, in the foreground (the first
    computer's supervisor owns the run: its files, its guards, its exit code). This node writes only its plan.json
    and the trainer's random-number state of its own ranks."""
    import subprocess
    import sys

    from engine.llm.training import launcher

    try:
        job = json.loads(Path(args.join).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"--join: {exc}", file=sys.stderr)
        return 2
    node, refusal = _node_job(args, job if isinstance(job, dict) else {}, settings)
    given = Path(args.python).expanduser() if args.python else None
    python = (str(given) if given and given.is_file() else detect_env(args.python).python) if node else None
    if node is None or not python:
        print(f"Not joined: {refusal or 'no training Python with torch here (--python)'}", file=sys.stderr)
        return 2
    node["python"] = python
    job_file = Path(node["out_dir"]) / "plan.json"
    job_file.write_text(json.dumps(node, indent=1), encoding="utf-8")
    layout = layout_of(node)
    script = Path(__file__).resolve().with_name("train_lora.py")
    environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
                   **launcher.gpu_environment(launcher.plan_devices(node.get("plan") or {})[:layout.nproc_per_node],
                                              layout.nproc_per_node), **launcher.platform_environment()}
    print(f"Joining the run at {layout.master_addr}:{layout.master_port} as computer {layout.node_rank} of "
          f"{layout.nodes} ({layout.nproc_per_node} process(es) here); the first computer shows its progress",
          flush=True)
    return subprocess.call(launcher.command(python, script, job_file, layout.nproc_per_node, layout=layout),
                           cwd=str(script.parents[2]), env=environment)


# train_lora's --data default
DEFAULT_DATA = Path(__file__).resolve().parents[2] / "data" / "training" / "trajectories"

__all__ = ["EXIT_FILE", "Follower", "Launched", "add_arguments", "agree", "arrange", "choose", "command",
           "device_index", "finish", "job_fields", "join", "local_rank", "main", "rank", "report", "run_worker",
           "sharded", "trainer_arguments", "world", "world_of"]
