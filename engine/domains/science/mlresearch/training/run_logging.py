"""
UNS-10: where a fine-tuning run writes its training logs, chosen per run (`log_to`: finetune_read plan, finetune_run
start, the Training page, the YAML configuration, train_lora.py --log-to). Standard library only.

  none            the default: nothing is written, the run is exactly as before
  tensorboard     TensorBoard event files in <run>/logs/tensorboard (torch.utils.tensorboard, else tensorboardX)
  wandb_offline   a Weights & Biases run in OFFLINE mode in <run>/logs/wandb (WANDB_MODE=offline; never online,
                  no account needed)
  both            the two

The libraries are looked up in the training Python (never imported here, never installed): a missing one is named
with the command that would install it, and the run is not started until the owner installs it or picks none.
The worker side is scripts/training/lora_scalars.py.
"""

from __future__ import annotations

from pathlib import Path

NONE, TENSORBOARD, WANDB, BOTH = "none", "tensorboard", "wandb_offline", "both"
TARGETS = (NONE, TENSORBOARD, WANDB, BOTH)
FOLDER = "logs"
SINK_FOLDERS = {TENSORBOARD: "tensorboard", WANDB: "wandb"}
# Each sink: the packages that provide it (any one is enough) and the one to install when none is there
LIBRARIES = {TENSORBOARD: (("tensorboard", "tensorboardX"), "tensorboard"), WANDB: (("wandb",), "wandb")}


def validate(value: object) -> str:
    """The run's choice; absent / empty -> none; ValueError naming the choices."""
    if value is None or value == "":
        return NONE
    if str(value) not in TARGETS:
        raise ValueError(f"log_to: one of {', '.join(TARGETS)}")
    return str(value)


def sinks(target: str) -> list[str]:
    """The writers of a choice: [] for none, both -> tensorboard and wandb_offline."""
    return [TENSORBOARD, WANDB] if target == BOTH else [] if target in (NONE, "") else [target]


def package_names(target: str) -> tuple[str, ...]:
    """The packages to look up in the training Python for this choice."""
    return tuple(name for sink in sinks(target) for name in LIBRARIES[sink][0])


def missing(target: str, packages: dict) -> list[str]:
    """The packages to install for this choice (installed versions in `packages`; None or absent = not installed)."""
    return [LIBRARIES[sink][1] for sink in sinks(target)
            if not any(packages.get(name) for name in LIBRARIES[sink][0])]


def install_command(python: str | None, names: list[str]) -> str:
    """The command the owner may run (CarlEgid never runs it)."""
    if not names:
        return ""
    return f"{python or 'python'} -m pip install {' '.join(names)}"


def check(target: str, python: str | None, packages: dict) -> dict:
    """The plan's logging facts: the choice, the folder, and what is missing with its install command."""
    absent = missing(target, packages)
    return {"to": target, "folder": f"<run>/{FOLDER}", "missing": absent, "install": install_command(python, absent)}


def refusal(facts: dict) -> str:
    """Why a run with this choice cannot start here ("" = it can)."""
    if not facts.get("missing"):
        return ""
    return (f"training logs '{facts['to']}' need {', '.join(facts['missing'])} in the training Python. Install "
            f"(ask the user first): {facts['install']}; or choose log_to none")


def sink_folder(run_dir: Path, sink: str) -> Path:
    return Path(run_dir) / FOLDER / SINK_FOLDERS[sink]


def view(run_dir: Path) -> dict:
    """The page's "Open logs": the folders this run wrote and the commands to look at them (nothing is run)."""
    run_dir = Path(run_dir)
    found = {sink: sink_folder(run_dir, sink) for sink in SINK_FOLDERS if sink_folder(run_dir, sink).is_dir()}
    commands = []
    if TENSORBOARD in found:
        commands.append(f'tensorboard --logdir "{found[TENSORBOARD]}"')
    return {"folder": str(run_dir / FOLDER) if found else "", "tensorboard": str(found.get(TENSORBOARD, "")),
            "wandb": str(found.get(WANDB, "")), "commands": commands}

