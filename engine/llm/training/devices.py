"""
The Devices choice of a fine-tuning run (PC-5.2), the same rules for the Training page and the planner:

  this_gpu   one process on one GPU: the run of before (the default; the owner's single 8 GB card)
  all_gpus   one process per GPU of this computer, DDP (each GPU a whole copy, the batch split) or FSDP (the
             weights sharded over the GPUs); needs two GPUs or more
  machines   several computers, DDP: every computer of mlresearch.training_machines starts one node, the first one
             is the rendezvous (its address and port); needs two computers and this computer's position in the list
             (mlresearch.training_this_machine, each computer's own local settings). Always over gloo: every node
             must use the same backend and Windows has no NCCL (the owner's second PC is a Windows one)

What this computer has is read from nvidia-smi (detect_gpus), never by importing torch, and only when the Training page
asks (never at the engine's start). A choice that cannot run says why with a reason code the page words in its own
language. Nothing secret is ever part of a machine entry: an address and a port only (a user, a password, a scheme or
a path is refused).
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any

from engine.llm.training.launcher import DDP, DEFAULT_PORT, FSDP, GLOO, STRATEGIES, Layout, backend_for

THIS_GPU, ALL_GPUS, MACHINES = "this_gpu", "all_gpus", "machines"
MODES = (THIS_GPU, ALL_GPUS, MACHINES)
AUTO = "auto"
LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
HOSTNAME = re.compile(rf"^(?=.{{1,253}}$){LABEL}(?:\.{LABEL})*$")
# Reason codes (the page's own words for each, training_devices.js)
NO_GPU, ONE_GPU, NO_MACHINES, ONE_MACHINE, THIS_UNKNOWN, BAD_MACHINE = (
    "no_gpu", "one_gpu", "no_machines", "one_machine", "this_machine_unknown", "machine_refused")


@dataclass(frozen=True)
class Machine:
    address: str
    port: int = DEFAULT_PORT


def _address(value: Any) -> str:
    """A host name or an IP address, else "" (a URL, user@host, a path or a port inside are refused)."""
    text = str(value or "").strip()
    try:
        return str(ipaddress.ip_address(text.strip("[]")))
    except ValueError:
        return text if HOSTNAME.match(text) else ""


def machines_of(raw: Any) -> tuple[list[Machine], list[str]]:
    """mlresearch.training_machines checked: [{address, port}] in order, the first the rendezvous; (machines, the
    problems of each entry left out). A bare "host" or "host:port" text entry is read as well."""
    found, problems = [], []
    for index, entry in enumerate(raw if isinstance(raw, list) else []):
        if isinstance(entry, str):
            host, _, port = entry.strip().rpartition(":") if entry.count(":") == 1 else (entry, "", "")
            entry = {"address": host or entry, "port": port or DEFAULT_PORT}
        if not isinstance(entry, dict):
            problems.append(f"entry {index + 1}: an address and a port")
            continue
        unknown = sorted(set(entry) - {"address", "port"})
        address = _address(entry.get("address"))
        try:
            port = int(entry.get("port") or DEFAULT_PORT)
        except (TypeError, ValueError):
            port = 0
        if unknown:
            problems.append(f"entry {index + 1}: only address and port ({', '.join(unknown)} left out)")
            continue
        if not address or not 1024 <= port <= 65535:
            wanted = "a port 1024-65535" if address else "a host name or an IP address"
            problems.append(f"entry {index + 1}: {wanted}")
            continue
        found.append(Machine(address, port))
    return found, problems


def mode_of(value: Any) -> str:
    """A Devices argument as a mode; "" = absent (the settings decide, as before)."""
    text = str(value or "").strip().lower()
    return text if text in MODES else ""


def strategy_of(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in STRATEGIES else ""


def default_mode(training_gpus: int, gpu_count: int) -> str:
    """What the settings choose: one GPU unless mlresearch.training_gpus asks for more and there are more."""
    return ALL_GPUS if int(training_gpus) != 1 and gpu_count >= 2 else THIS_GPU


def parse_gpus(text: str) -> list[dict]:
    """nvidia-smi --query-gpu=index,name,memory.total rows; [] when unreadable."""
    found = []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split(",")]
        if len(cells) < 3 or not cells[0].isdigit():
            continue
        try:
            total = int(float(cells[-1]))
        except ValueError:
            total = 0                                   # a unified-memory GPU reports [N/A]
        found.append({"index": int(cells[0]), "name": ",".join(cells[1:-1]), "total_mb": total})
    return found


async def detect_gpus() -> list[dict]:
    """This computer's NVIDIA GPUs (index, name, memory), from nvidia-smi; [] without it."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick

    code, output = await run_quick([nvidia_smi(), "--query-gpu=index,name,memory.total",
                                    "--format=csv,noheader,nounits"], timeout=10)
    return parse_gpus(output) if code == 0 else []


def offer(gpus: list[dict], ml: Any, system: str | None = None) -> dict:
    """What the page offers: each mode available or not (with its reason code), the default, the machines."""
    count = len(gpus)
    machines, problems = machines_of(getattr(ml, "training_machines", None) or [])
    try:
        this = int(getattr(ml, "training_this_machine", 0) or 0)
    except (TypeError, ValueError):
        this = -1
    if problems:
        several = BAD_MACHINE
    elif not machines:
        several = NO_MACHINES
    elif len(machines) < 2:
        several = ONE_MACHINE
    elif not 0 <= this < len(machines):
        several = THIS_UNKNOWN
    else:
        several = ""
    strategy = strategy_of(getattr(ml, "training_strategy", "")) or AUTO
    return {
        "gpus": gpus, "count": count, "default": default_mode(getattr(ml, "training_gpus", 1), count),
        "modes": [{"id": THIS_GPU, "available": True, "reason": "" if count else NO_GPU},
                  {"id": ALL_GPUS, "available": count >= 2,
                   "reason": "" if count >= 2 else ONE_GPU if count else NO_GPU},
                  {"id": MACHINES, "available": not several, "reason": several}],
        "strategy": strategy, "strategies": list(STRATEGIES),
        "machines": [{"address": m.address, "port": m.port, "main": i == 0, "this": i == this}
                     for i, m in enumerate(machines)],
        "problems": problems, "backend": backend_for("cuda" if count else "cpu", system)}


def several_refusal(ml: Any) -> str:
    """Why a run over several computers cannot start here ("" = it can), in words for the plan."""
    reason = offer([], ml)["modes"][2]["reason"]
    return {NO_MACHINES: "no computers listed in mlresearch.training_machines (the address and port of each)",
            ONE_MACHINE: "only one computer in mlresearch.training_machines: list every computer of the run",
            THIS_UNKNOWN: "mlresearch.training_this_machine is not a position of mlresearch.training_machines",
            BAD_MACHINE: "mlresearch.training_machines: " + "; ".join(machines_of(
                getattr(ml, "training_machines", None) or [])[1])}.get(reason, "")


def layout_for(mode: str, strategy: str, ml: Any, local_processes: int) -> Layout | None:
    """The job's "distributed" block for a chosen mode: None for one process and for DDP on one computer (FEAT-17's
    job, unchanged); FSDP on one computer; one node of several computers (always DDP)."""
    if mode == MACHINES:
        machines, _ = machines_of(getattr(ml, "training_machines", None) or [])
        main, this = machines[0], int(getattr(ml, "training_this_machine", 0) or 0)
        return Layout(strategy=DDP, nodes=len(machines), node_rank=this, master_addr=main.address,
                      master_port=main.port, nproc_per_node=max(1, int(local_processes)), backend=GLOO)
    if mode == ALL_GPUS and strategy == FSDP and local_processes > 1:
        return Layout(strategy=FSDP, nproc_per_node=int(local_processes))
    return None
