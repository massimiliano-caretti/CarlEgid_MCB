"""
The environment file of a project (<project>/.carlegid/environment.yaml): parsed and validated, never executed here.

One environment (named "default") at the top level, or several under `environments:`. Every key is optional:

    base: host                  # "host" (default): the host sandbox (bubblewrap); or an image, e.g. python:3.12-slim
    setup: |                    # run once and cached (container: an image layer; bubblewrap: a cache folder)
      pip install -r requirements.txt
    env: {PYTHONHASHSEED: "0"}  # plain variables; a secret-looking name is refused here (it goes under secrets)
    secrets: [PYPI_TOKEN]       # names of CarlEgid's secret store, injected into the task runs only
    network: none               # none (default) | registries | a list of domains ("example.org", "*.example.org")
    resources: {cpus: 2, memory_mb: 4096}
    setup_timeout_s: 1800

Validation is strict (an unknown key is an error, not a warning): a typo must never widen what a run may do.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.sandbox.core.mounts import SECRET_ENV

FILE = Path(".carlegid") / "environment.yaml"
DEFAULT_NAME = "default"
HOST = "host"
NETWORK_NONE, NETWORK_REGISTRIES, NETWORK_DOMAINS = "none", "registries", "domains"
MAX_FILE_BYTES = 64 * 1024
MAX_SETUP_CHARS = 20000
MAX_ENVIRONMENTS = 16
MAX_DOMAINS = 64
MIN_MEMORY_MB, MAX_SETUP_TIMEOUT_S, DEFAULT_SETUP_TIMEOUT_S = 256, 3600, 1800
KEYS = {"base", "setup", "env", "secrets", "network", "resources", "setup_timeout_s"}
RESOURCE_KEYS = {"cpus", "memory_mb"}

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# An image reference: [registry[:port]/]path[:tag][@digest], no spaces, no option-like start
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:-]{0,199}(@sha256:[a-f0-9]{64})?$")
DOMAIN = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class EnvironmentUnusable(ValueError):
    """An environment that cannot be used, with the text for the person (created with msg())."""


# --------------------------------------------------------------------------- #
# One environment
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class EnvironmentSpec:
    name: str
    base: str = HOST
    setup: str = ""
    env: tuple[tuple[str, str], ...] = ()
    secrets: tuple[str, ...] = ()
    network: str = NETWORK_NONE
    domains: tuple[str, ...] = ()
    cpus: float = 0.0                   # 0 = not limited beyond the sandbox's own limits
    memory_mb: int = 0
    setup_timeout_s: int = DEFAULT_SETUP_TIMEOUT_S

    @property
    def uses_container(self) -> bool:
        return self.base != HOST

    def hosts(self) -> tuple[str, ...]:
        """The network allow-list of the runs (() = no network at all)."""
        if self.network == NETWORK_NONE:
            return ()
        from engine.sandbox.network.proxy import allowlist

        return allowlist(["registries"] if self.network == NETWORK_REGISTRIES else [], list(self.domains))

    def public(self) -> dict[str, Any]:
        """What the interface shows (secret NAMES only: their values never leave the secret store)."""
        return {"name": self.name, "base": self.base, "setup": self.setup, "env": dict(self.env),
                "secrets": list(self.secrets), "network": self.network, "domains": list(self.domains),
                "cpus": self.cpus, "memory_mb": self.memory_mb, "setup_timeout_s": self.setup_timeout_s,
                "container": self.uses_container}


# --------------------------------------------------------------------------- #
# Parsing and validation
# --------------------------------------------------------------------------- #

def _network(name: str, value: Any) -> tuple[str, tuple[str, ...]]:
    if value is None or value == NETWORK_NONE or value is False:
        return NETWORK_NONE, ()
    if value == NETWORK_REGISTRIES:
        return NETWORK_REGISTRIES, ()
    if isinstance(value, dict) and set(value) == {"allow"}:
        value = value["allow"]
    if not isinstance(value, list) or not value or len(value) > MAX_DOMAINS:
        raise EnvironmentUnusable(msg("Environment {name}: network must be none, registries or a list of domains", name=name))
    domains = []
    for raw in value:
        domain = str(raw or "").strip().lower().rstrip(".")
        if not isinstance(raw, str) or not DOMAIN.match(domain):
            raise EnvironmentUnusable(msg("Environment {name}: the domain {domain} is not valid", name=name, domain=str(raw)[:80]))
        domains.append(domain)
    return NETWORK_DOMAINS, tuple(sorted(set(domains)))


def _variables(name: str, value: Any) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise EnvironmentUnusable(msg("Environment {name}: env must be a mapping of variables", name=name))
    pairs = []
    for key, raw in value.items():
        text = str(key)
        if not VARIABLE.match(text) or SECRET_ENV.search(text) or not isinstance(raw, (str, int, float, bool)):
            raise EnvironmentUnusable(msg("Environment {name}: the variable {variable} is not valid (a name of letters, "
                                       "digits and _, a text value; a secret goes under secrets)", name=name,
                                       variable=text[:64]))
        pairs.append((text, str(raw)))
    return tuple(sorted(pairs))


def _secrets(name: str, value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise EnvironmentUnusable(msg("Environment {name}: secrets must be a list of names", name=name))
    for raw in value:
        if not isinstance(raw, str) or not VARIABLE.match(raw):
            raise EnvironmentUnusable(msg("Environment {name}: the secret name {variable} is not valid", name=name,
                                       variable=str(raw)[:64]))
    return tuple(sorted(set(value)))


def _number(name: str, field: str, value: Any, low: float, high: float, whole: bool) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = -1.0
    if isinstance(value, bool) or not low <= number <= high or (whole and number != int(number)):
        raise EnvironmentUnusable(msg("Environment {name}: {field} must be a number between {low} and {high}", name=name,
                                   field=field, low=low if not whole else int(low), high=high if not whole else int(high)))
    return number


def parse_one(name: str, data: Any) -> EnvironmentSpec:
    """One environment from its mapping; raises EnvironmentUnusable on the first problem."""
    if not NAME.match(name):
        raise EnvironmentUnusable(msg("Environment name {name} is not valid: letters, digits, - and _ only", name=name[:40]))
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise EnvironmentUnusable(msg("Environment {name}: its settings must be a mapping", name=name))
    unknown = sorted(set(map(str, data)) - KEYS)
    if unknown:
        raise EnvironmentUnusable(msg("Environment {name}: unknown setting {field}", name=name, field=unknown[0][:40]))
    base = str(data.get("base") or HOST).strip()
    if base != HOST and not IMAGE.match(base):
        raise EnvironmentUnusable(msg("Environment {name}: base must be host or an image name", name=name))
    setup = data.get("setup") or ""
    if isinstance(setup, list):
        setup = "\n".join(str(line) for line in setup)
    if not isinstance(setup, str) or len(setup) > MAX_SETUP_CHARS:
        raise EnvironmentUnusable(msg("Environment {name}: setup must be text of at most {count} characters", name=name,
                                   count=MAX_SETUP_CHARS))
    network, domains = _network(name, data.get("network"))
    resources = data.get("resources") or {}
    if not isinstance(resources, dict) or set(map(str, resources)) - RESOURCE_KEYS:
        raise EnvironmentUnusable(msg("Environment {name}: resources takes cpus and memory_mb only", name=name))
    cpus = _number(name, "cpus", resources["cpus"], 0.1, float(os.cpu_count() or 1), False) if "cpus" in resources else 0.0
    memory = int(_number(name, "memory_mb", resources["memory_mb"], MIN_MEMORY_MB, 1 << 20, True)) \
        if "memory_mb" in resources else 0
    timeout = int(_number(name, "setup_timeout_s", data["setup_timeout_s"], 10, MAX_SETUP_TIMEOUT_S, True)) \
        if "setup_timeout_s" in data else DEFAULT_SETUP_TIMEOUT_S
    return EnvironmentSpec(name, base, setup.strip(), _variables(name, data.get("env")), _secrets(name, data.get("secrets")),
                           network, domains, round(cpus, 2), memory, timeout)


def parse_text(text: str) -> dict[str, EnvironmentSpec]:
    """Every environment of the file's text (an empty file: none); raises EnvironmentUnusable."""
    import yaml

    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise EnvironmentUnusable(msg("The environment file is larger than {count} KB", count=MAX_FILE_BYTES // 1024))
    try:
        data = yaml.safe_load(text) if text.strip() else None
    except yaml.YAMLError as exc:
        raise EnvironmentUnusable(msg("The environment file is not valid YAML: {error}", error=str(exc)[:200])) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise EnvironmentUnusable(msg("The environment file must be a mapping of settings"))
    if "environments" in data:
        group = data["environments"]
        if set(data) != {"environments"} or not isinstance(group, dict) or len(group) > MAX_ENVIRONMENTS:
            raise EnvironmentUnusable(msg("The environment file must be a mapping of settings"))
        return {str(name): parse_one(str(name), value) for name, value in group.items()}
    return {DEFAULT_NAME: parse_one(DEFAULT_NAME, data)}


def file_of(project_root: Path) -> Path:
    return Path(project_root) / FILE


def read_text(project_root: Path) -> str:
    """The file's text ("" = no file); a symbolic link or an oversized file is refused."""
    path = file_of(project_root)
    if not path.exists():
        return ""
    if path.is_symlink() or not path.is_file():
        raise EnvironmentUnusable(msg("The environment file cannot be a symbolic link"))
    if path.stat().st_size > MAX_FILE_BYTES:
        raise EnvironmentUnusable(msg("The environment file is larger than {count} KB", count=MAX_FILE_BYTES // 1024))
    return path.read_text(encoding="utf-8")


def load(project_root: Path) -> dict[str, EnvironmentSpec]:
    """The project's environments ({} = no file); raises EnvironmentUnusable."""
    return parse_text(read_text(project_root))


def find(project_root: Path, name: str) -> EnvironmentSpec:
    environments = load(project_root)
    chosen = environments.get(name or DEFAULT_NAME)
    if chosen is None:
        raise EnvironmentUnusable(msg("Environment {name} is not defined in .carlegid/environment.yaml of the project "
                                   "(defined: {names})", name=name or DEFAULT_NAME,
                                   names=", ".join(sorted(environments)) or "-"))
    return chosen


def save_text(project_root: Path, text: str) -> dict[str, EnvironmentSpec]:
    """Validates and writes the file (atomically); returns its environments. Raises EnvironmentUnusable."""
    environments = parse_text(text)
    path = file_of(project_root)
    if path.is_symlink() or (path.parent.exists() and path.parent.is_symlink()):
        raise EnvironmentUnusable(msg("The environment file cannot be a symbolic link"))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)
    return environments
