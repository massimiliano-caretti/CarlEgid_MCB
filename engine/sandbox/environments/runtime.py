"""
The environment a task's runs use (RunEnvironment): how plan_for (engine/sandbox/core/plan.py) turns every sandboxed
run of an attempt into a run of that environment.

A run of an environment:
  - always the task profile, always isolated (an approved host call is isolated too: nothing escapes the environment)
  - backend: a container of the environment's image (the setup's cached layer, or the base image) or bubblewrap ("host"
    environments, the setup's cache folder bound read-only); never the container fallback of the bubblewrap backend
  - network: the environment's policy, whatever the purpose or the call asks: none = no network at all; registries or
    domains = the limited network of engine/sandbox/network/proxy.py with that allow-list (bubblewrap: the relay inside
    the namespace; container: the proxy's socket folder and the relay bound read-only, the relay run by the image's
    python3; no python3 in the image = no network, fails closed)
  - resources: the environment's memory and CPUs over the sandbox's own limits
  - variables: the environment's plain variables, then its secrets. A secret's VALUE is never in a command line, a
    log or an image: bubblewrap inherits it from the run's process environment, a container gets `-e NAME` (the
    engine reads the value from its own environment); SandboxPlan.describe() lists names only.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.sandbox.environments.spec import EnvironmentSpec

RELAY_PYTHON = "python3"                 # the relay inside a container runs on the image's own interpreter
VENV_FOLDER, NODE_FOLDER = "venv", "node_modules"
CACHE_VARIABLE = "CARLEGID_ENV_CACHE"


class AgentOverrides:
    """The agent settings as one environment's runs see them: the overridden names first, the rest unchanged."""

    def __init__(self, base: Any, **overrides: Any):
        self._base = base
        self._overrides = overrides

    def __getattr__(self, name: str) -> Any:
        overrides = self.__dict__.get("_overrides", {})
        if name in overrides:
            return overrides[name]
        return getattr(self.__dict__["_base"], name)


def runtime_variables(cache: Path | None) -> dict[str, str]:
    """A host environment's cache folder in the runs: its venv and node_modules first on the PATH."""
    if cache is None:
        return {}
    variables = {CACHE_VARIABLE: str(cache)}
    path = [str(cache / VENV_FOLDER / "bin")] if (cache / VENV_FOLDER / "bin").is_dir() else []
    if path:
        variables["VIRTUAL_ENV"] = str(cache / VENV_FOLDER)
    if (cache / NODE_FOLDER).is_dir():
        variables["NODE_PATH"] = str(cache / NODE_FOLDER)
        path.append(str(cache / NODE_FOLDER / ".bin"))
    if path:
        variables["PATH"] = os.pathsep.join([*path, os.environ.get("PATH", "")])
    return variables


@dataclass
class RunEnvironment:
    spec: EnvironmentSpec
    image: str = ""                       # container: the image of the runs
    engine: str = ""                      # container: the engine program
    cache: Path | None = None             # host: the setup's cache folder (read-only in the runs)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def in_container(self) -> bool:
        return bool(self.image)

    def agent_view(self, agent: Any) -> AgentOverrides:
        overrides: dict[str, Any] = {"sandbox": "task", "sandbox_network_limited": "off"}
        if self.in_container:
            overrides.update(sandbox_backend="container", sandbox_container_image=self.image,
                             sandbox_container_engine=Path(self.engine).name or "auto")
        else:
            overrides.update(sandbox_backend="bubblewrap", sandbox_container="off")
        if self.spec.memory_mb:
            overrides["sandbox_memory_mb"] = self.spec.memory_mb
        return AgentOverrides(agent, **overrides)

    def adjust_limits(self, limits: Any) -> Any:
        if limits is not None and self.spec.cpus:
            limits.cpus = self.spec.cpus
        return limits

    def variables(self) -> dict[str, str]:
        """The plain variables of the runs (no secret)."""
        return {"CARLEGID_ENVIRONMENT": self.name, **dict(self.spec.env), **runtime_variables(self.cache)}

    def injected(self) -> dict[str, str]:
        """Everything the runs get on top of the sandbox's environment: the variables, then the secrets."""
        return {**self.variables(), **self.secrets}

    def readable(self) -> list[Path]:
        return [self.cache] if self.cache is not None and self.cache.is_dir() else []

    def describe(self) -> dict[str, Any]:
        """For the run log and the interface: secret names only."""
        return {"name": self.name, "backend": "container" if self.in_container else "bubblewrap",
                "image": self.image, "network": self.spec.network, "hosts": list(self.spec.hosts()),
                "secrets": sorted(self.secrets)}


# --------------------------------------------------------------------------- #
# The command prefix of one run
# --------------------------------------------------------------------------- #

def without_unset(prefix: list[str], names: set[str]) -> list[str]:
    """A bubblewrap prefix that no longer unsets the injected names (the engine's own secrets stay unset)."""
    result, index = [], 0
    while index < len(prefix):
        if prefix[index] == "--unsetenv" and index + 1 < len(prefix) and prefix[index + 1] in names:
            index += 2
            continue
        result.append(prefix[index])
        index += 1
    return result


def container_inserts(prefix: list[str], engine: str, names: list[str], mounts: list[Path]) -> list[str]:
    """`-e NAME` (the value from the engine's environment) and read-only mounts, right after `<engine> run`."""
    try:
        at = prefix.index(engine) + 2
    except ValueError:
        return prefix
    extra: list[str] = []
    for name in names:
        extra += ["-e", name]
    for path in mounts:
        extra += ["-v", f"{path}:{path}:ro"]
    return [*prefix[:at], *extra, *prefix[at:]]


def environment_prefix(environment: RunEnvironment, prefix: list[str], endpoint: Any, in_container: bool,
                       python: str) -> tuple[list[str], list[str], bool]:
    """
    (prefix, relay, enforced) of a run of the environment: the sandbox prefix adjusted for its variables and, with an
    allow-list, the relay of the limited network (enforced: the only way out of the run's network namespace).
    """
    names = set(environment.injected())
    if not in_container:
        prefix = without_unset(prefix, names)
        relay = endpoint.relay_argv(python) if endpoint is not None and prefix else []
        return prefix, relay, bool(relay)
    mounts: list[Path] = []
    relay: list[str] = []
    if endpoint is not None:
        from engine.sandbox.network.proxy import RELAY_SCRIPT

        mounts = [Path(endpoint.folder), RELAY_SCRIPT.parent]
        relay = endpoint.relay_argv(RELAY_PYTHON)
    return container_inserts(prefix, prefix[0] if prefix else "", sorted(names), mounts), relay, bool(relay)
