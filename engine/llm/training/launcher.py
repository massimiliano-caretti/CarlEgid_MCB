"""
How the supervisor starts a fine-tuning run's worker (PC-5.2; FEAT-17 before, in the domain folder's ddp_launch.py):

  one process      the script itself (`train_lora.py --worker plan.json`): the run of one GPU, exactly as before
  one computer     torchrun --standalone with one process per GPU, DDP or FSDP (the job's "distributed" block says
                   which; a job without it is DDP, FEAT-17's)
  several          torchrun as ONE node of several (--nnodes, --node_rank, --master_addr, --master_port): every
  computers        computer starts its own node, the first one of mlresearch.training_machines is the rendezvous

torchrun sets the variables every process reads (MASTER_ADDR, MASTER_PORT, RANK, WORLD_SIZE, LOCAL_RANK,
LOCAL_WORLD_SIZE); rank_environment gives the same ones to a process started without it. torchrun reports any
non-zero exit of a rank as its own failure, so every rank exits 0 and rank 0 writes its exit code into
<run>/worker_exit.json, which Launched reads back.

The GPUs of a run (plan.devices, set by lora_ddp.choose on a computer with several GPUs) are positions among the
GPUs the training Python sees, in PCI bus order (CUDA_DEVICE_ORDER=PCI_BUS_ID, nvidia-smi's order, also set for the
hardware probe): the worker sees only them (CUDA_VISIBLE_DEVICES) when they are not the first ones, and the engine's
VRAM checks read nvidia-smi's index of each (physical). One GPU: plan.devices is empty and nothing changes.

The collective backend: NCCL for NVIDIA / ROCm GPUs on Linux, gloo on Windows (no NCCL there) and on the CPU
(backend_for). torchrun's rendezvous store on Windows is built without libuv: USE_LIBUV=0 there.
"""

from __future__ import annotations

import json
import os
import platform
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

EXIT_FILE = "worker_exit.json"
DDP, FSDP = "ddp", "fsdp"
STRATEGIES = (DDP, FSDP)
NCCL, GLOO = "nccl", "gloo"
RUN_MODULE = "torch.distributed.run"           # torchrun, as a module of the training Python
DEFAULT_PORT = 29500                           # torchrun's own default rendezvous port


@dataclass(frozen=True)
class Layout:
    """A run over several processes as its job's "distributed" block records it (absent: DDP on one computer, or
    one process). world = every process of the run, on every computer."""
    strategy: str = DDP
    nodes: int = 1
    node_rank: int = 0
    master_addr: str = ""
    master_port: int = 0
    nproc_per_node: int = 1
    backend: str = ""                          # "" = backend_for(the plan's device) in the worker

    @property
    def world(self) -> int:
        return self.nodes * self.nproc_per_node

    @property
    def several_computers(self) -> bool:
        return self.nodes > 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def layout_of(job: Mapping[str, Any]) -> Layout | None:
    """The job's layout, None without one or when it is not a usable one (the run of before)."""
    raw = job.get("distributed") if isinstance(job, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    try:
        layout = Layout(strategy=str(raw.get("strategy") or DDP), nodes=int(raw.get("nodes") or 1),
                        node_rank=int(raw.get("node_rank") or 0), master_addr=str(raw.get("master_addr") or ""),
                        master_port=int(raw.get("master_port") or 0),
                        nproc_per_node=int(raw.get("nproc_per_node") or 1), backend=str(raw.get("backend") or ""))
    except (TypeError, ValueError):
        return None
    if layout.strategy not in STRATEGIES or layout.nodes < 1 or layout.nproc_per_node < 1 \
            or not 0 <= layout.node_rank < layout.nodes or layout.backend not in ("", NCCL, GLOO):
        return None
    if layout.nodes > 1 and not (layout.master_addr and 0 < layout.master_port < 65536):
        return None
    return layout


def _read(job_file: Path | str) -> dict:
    try:
        job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return job if isinstance(job, dict) else {}


def layout_from(job_file: Path | str) -> Layout | None:
    return layout_of(_read(job_file))


def command(python: str, script: Path | str, job_file: Path | str, world: int,
            checkpoint: Path | str | None = None, layout: Layout | None = None) -> list[str]:
    """The worker's command: the script itself for one process, torchrun with one process per GPU for more on one
    computer, torchrun as one node of the run for several computers (`world` is then this node's processes)."""
    tail = [str(script), "--worker", str(job_file)] + (["--from-checkpoint", str(checkpoint)] if checkpoint else [])
    if layout is not None and layout.several_computers:
        return [python, "-m", RUN_MODULE, f"--nnodes={layout.nodes}", f"--node_rank={layout.node_rank}",
                f"--master_addr={layout.master_addr}", f"--master_port={layout.master_port}",
                f"--nproc_per_node={layout.nproc_per_node}", *tail]
    if world <= 1:
        return [python, *tail]
    return [python, "-m", RUN_MODULE, "--standalone", f"--nproc_per_node={world}", *tail]


def world_of(job_file: Path | str) -> int:
    try:
        return int((_read(job_file).get("plan") or {}).get("world_size") or 1)
    except (ValueError, TypeError, AttributeError):
        return 1


def local_world(job_file: Path | str) -> int:
    """The processes this computer starts: the node's own for several computers, else the plan's world."""
    layout = layout_from(job_file)
    return layout.nproc_per_node if layout is not None and layout.several_computers else world_of(job_file)


def grouped(job_file: Path | str) -> bool:
    """Whether the worker is a group under torchrun (its exit code then read from EXIT_FILE)."""
    layout = layout_from(job_file)
    return world_of(job_file) > 1 or (layout is not None and layout.several_computers)


def backend_for(device: str, system: str | None = None) -> str:
    """The collective backend: NCCL for GPUs on Linux, gloo on Windows and on the CPU; "" = the trainer's own."""
    system = system or platform.system()
    if device == "cpu" or (device == "cuda" and system == "Windows"):
        return GLOO
    return NCCL if device == "cuda" else ""


def platform_environment(system: str | None = None) -> dict[str, str]:
    """Variables torchrun needs on this system: on Windows its rendezvous store without libuv."""
    return {"USE_LIBUV": "0"} if (system or platform.system()) == "Windows" else {}


def rank_environment(rank: int, world: int, master_addr: str, master_port: int, local_rank: int | None = None,
                     local_world_size: int | None = None) -> dict[str, str]:
    """torchrun's variables for one process started without it (the same names the worker reads)."""
    return {"MASTER_ADDR": str(master_addr), "MASTER_PORT": str(int(master_port)), "RANK": str(int(rank)),
            "WORLD_SIZE": str(int(world)), "LOCAL_RANK": str(int(rank if local_rank is None else local_rank)),
            "LOCAL_WORLD_SIZE": str(int(world if local_world_size is None else local_world_size))}


def plan_devices(plan: Mapping[str, Any]) -> list[int]:
    """The plan's GPUs (positions among the visible ones); the first world_size ones for a plan written before them;
    [] for a run of one GPU on a computer with one."""
    try:
        devices = [int(index) for index in plan.get("devices") or []]
        world = int(plan.get("world_size") or 1)
    except (ValueError, TypeError, AttributeError):
        return []
    return devices or (list(range(world)) if world > 1 else [])


def devices_of(job_file: Path | str) -> list[int]:
    """plan_devices of a job file ([] when it is unreadable)."""
    try:
        return plan_devices(_read(job_file).get("plan") or {})
    except AttributeError:
        return []


def _visible(environ: Mapping[str, str]) -> list[str] | None:
    value = environ.get("CUDA_VISIBLE_DEVICES")
    return None if value is None else [entry.strip() for entry in value.split(",") if entry.strip()]


def physical(devices: list[int], environ: Mapping[str, str] | None = None) -> list[int] | None:
    """nvidia-smi's index of each of the run's GPUs; None when it cannot be told (CUDA_VISIBLE_DEVICES by UUID, or a
    position it does not have)."""
    visible = _visible(os.environ if environ is None else environ)
    if visible is None:
        return [int(index) for index in devices]
    try:
        return [int(visible[index]) for index in devices]
    except (ValueError, IndexError):
        return None


def gpu_environment(devices: list[int], world: int, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The worker's GPU variables: nvidia-smi's (PCI bus) order as the plan's probe, and only the run's GPUs visible
    when they are not the first `world` ones (their order kept: local rank r trains on devices[r])."""
    environ = os.environ if environ is None else environ
    found = {"CUDA_DEVICE_ORDER": environ.get("CUDA_DEVICE_ORDER") or "PCI_BUS_ID"}
    if not devices or list(devices) == list(range(max(1, world))):
        return found
    visible = _visible(environ)
    try:
        chosen = [visible[index] for index in devices] if visible is not None else [str(int(i)) for i in devices]
    except IndexError:
        return found                                  # positions it does not have: the visible GPUs as they are
    return {**found, "CUDA_VISIBLE_DEVICES": ",".join(chosen)}


class Launched:
    """The worker group as the supervisor sees one worker: its pid and signals, and rank 0's exit code (torchrun
    itself answers 0 when every rank exited 0)."""

    def __init__(self, process: Any, run_dir: Path):
        self._process, self._file = process, Path(run_dir) / EXIT_FILE
        self.pid = process.pid

    def _code(self, code: int | None) -> int | None:
        if code != 0:
            return code
        try:
            return int(json.loads(self._file.read_text(encoding="utf-8"))["code"])
        except (OSError, ValueError, KeyError, TypeError):
            return code

    def poll(self) -> int | None:
        return self._code(self._process.poll())

    def wait(self, timeout: float | None = None) -> int | None:
        return self._code(self._process.wait(timeout=timeout))

    @property
    def returncode(self) -> int | None:
        return self._code(self._process.returncode)

    def send_signal(self, sig: int) -> None:
        self._process.send_signal(sig)

    def terminate(self) -> None:
        self._process.terminate()

    def kill(self) -> None:
        self._process.kill()
