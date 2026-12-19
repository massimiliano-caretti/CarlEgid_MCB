"""
The image a project declares for its session container, read in this order (never executed here):

  1. .devcontainer/devcontainer.json (or .devcontainer.json at the root): its "image". A "build" with a Dockerfile
     names no image: CarlEgid looks for the tag localhost/carlegid-devcontainer-<folder>:latest, which only the
     person builds (the exact command is in the message); CarlEgid never builds one. The other keys (features,
     postCreateCommand, mounts, forwardPorts, ...) are not used: only what the sandbox can guarantee.
  2. .carlegid/sandbox.yaml: image, mounts (read-only, each at its own path), env, setup (commands run once in each
     new container, before its first command), setup_network (true: the setup needs the Internet; it then runs once
     per chat in a short networked container, after the user's OK: manager.py, binding.py). With a devcontainer image
     too, the devcontainer's image wins and the file still gives the mounts, variables and setup.
  3. agent.sandbox_container_image: the sandbox's default image.

devcontainer.json is JSON with comments: // and /* */ comments and trailing commas are accepted. sandbox.yaml is
checked strictly (an unknown key is an error, not a warning): a typo must never widen what a command may do, and a
file with an error is not used at all (the session stays in bubblewrap and says why).

A read-only mount follows what bubblewrap already shows the sandboxed code: a folder outside HOME (never the root,
nor /media, /mnt, nor /run, /proc, /sys, /dev: the host's sockets and kernel views), a folder of the project, or a
toolchain folder of HOME (agent.sandbox_toolchains included). Anything else of HOME, and every key or secret folder,
is refused with its reason.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.sandbox.core.mounts import DEFAULT_HIDDEN_PATHS, NEVER_WRITABLE_PARTS, RUN_FOLDERS, SECRET_ENV, _under

DEVCONTAINER_FILES = (Path(".devcontainer") / "devcontainer.json", Path(".devcontainer.json"))
SANDBOX_FILE = Path(".carlegid") / "sandbox.yaml"
KEYS = {"image", "mounts", "env", "setup", "setup_network"}
MAX_FILE_BYTES = 64 * 1024
MAX_MOUNTS, MAX_VARIABLES, MAX_SETUP, MAX_SETUP_CHARS = 16, 64, 20, 4000
# An image reference: [registry[:port]/]path[:tag][@digest], no spaces, no option-like start (as environments/spec.py)
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:-]{0,199}(@sha256:[a-f0-9]{64})?$")
VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# Variables the container sets itself: a project cannot change where HOME, the caches or the marks are
RESERVED = {"HOME", "PATH", "XDG_CACHE_HOME", "PIP_CACHE_DIR", "UV_CACHE_DIR", "npm_config_cache", "CARLEGID_SANDBOX",
            "CARLEGID_NETWORK", "CARLEGID_EXEC", "CARLEGID_SCRATCH"}
SECRET_FOLDERS = {".aws", ".azure", ".kube", ".docker", ".netrc", ".git-credentials", ".config"}
SOURCE_DEVCONTAINER, SOURCE_SANDBOX_FILE, SOURCE_DEFAULT = "devcontainer", "sandbox.yaml", "default"
BUILD_TAG = "localhost/carlegid-devcontainer-{name}:latest"


@dataclass(frozen=True)
class Declaration:
    image: str
    source: str                             # devcontainer | sandbox.yaml | default
    file: str = ""                          # the file the image came from, relative to the project
    mounts: tuple[str, ...] = ()            # read-only, at their own path (the allowed ones)
    env: tuple[tuple[str, str], ...] = ()
    setup: tuple[str, ...] = ()
    build: str = ""                         # devcontainer "build": the command the person runs to make `image`
    refused: tuple[str, ...] = ()           # mounts refused, each with its reason (shown in Settings)
    error: str = ""                         # a file that cannot be used: the session stays in bubblewrap
    # sandbox.yaml setup_network: true = the setup commands need the network (pip / npm / uv installs): they run once
    # per chat in a short networked container of the same image, folders and cache volume, after the user's OK
    # (PC-3.1, owner 2026-12-10); false = they run in the session container, offline
    setup_network: bool = False

    def digest(self) -> str:
        """What a container of this declaration is: a change of any of it gives a new container."""
        text = json.dumps([self.image, self.mounts, self.env, self.setup, self.setup_network], ensure_ascii=False)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def public(self) -> dict[str, Any]:
        return {"image": self.image, "source": self.source, "file": self.file, "mounts": list(self.mounts),
                "env": sorted(name for name, _ in self.env), "setup": len(self.setup),
                "setup_network": self.setup_network, "build": self.build,
                "refused": list(self.refused), "error": self.error}


# --------------------------------------------------------------------------- #
# devcontainer.json (JSON with comments)
# --------------------------------------------------------------------------- #

def strip_jsonc(text: str) -> str:
    """JSON with // and /* */ comments and trailing commas -> plain JSON (strings left as they are)."""
    out: list[str] = []
    index, length, in_string = 0, len(text), False
    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if char == "\\" and index + 1 < length:
                out.append(text[index + 1])
                index += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            out.append(char)
        elif text.startswith("//", index):
            end = text.find("\n", index)
            index = length if end < 0 else end
            continue
        elif text.startswith("/*", index):
            end = text.find("*/", index + 2)
            index = length if end < 0 else end + 2
            continue
        elif char == ",":
            ahead = index + 1
            while ahead < length and text[ahead] in " \t\r\n":
                ahead += 1
            if ahead < length and text[ahead] in "}]":
                index += 1                              # a trailing comma
                continue
            out.append(char)
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _read(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"{path.name} is larger than {MAX_FILE_BYTES // 1024} KB")
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{path.name} cannot be read: {exc}") from exc


def slug(name: str) -> str:
    text = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-._")
    return text[:60] or "project"


def devcontainer_image(project: Path, engine_name: str = "podman") -> tuple[str, str, str]:
    """(image, build command, the file relative to the project); ("", "", "") = no devcontainer.json."""
    for relative in DEVCONTAINER_FILES:
        text = _read(project / relative)
        if text is None:
            continue
        try:
            data = json.loads(strip_jsonc(text))
        except ValueError as exc:
            raise ValueError(f"{relative} is not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{relative} is not a JSON object")
        image = data.get("image")
        if isinstance(image, str) and image.strip():
            return _image(image, str(relative)), "", str(relative)
        build = data.get("build") if isinstance(data.get("build"), dict) else {}
        dockerfile = build.get("dockerfile") or build.get("dockerFile") or data.get("dockerFile")
        if isinstance(dockerfile, str) and dockerfile.strip():
            folder = (project / relative).parent
            context = folder / str(build.get("context") or ".")
            tag = BUILD_TAG.format(name=slug(project.name))
            command = f"{engine_name} build -t {tag} -f {folder / dockerfile} {context}"
            return tag, command, str(relative)
        raise ValueError(f"{relative} names neither an image nor a Dockerfile to build (compose is not supported)")
    return "", "", ""


def _image(value: Any, where: str) -> str:
    text = str(value or "").strip()
    if not IMAGE.match(text):
        raise ValueError(f"{where}: the image name {text[:80]!r} is not valid")
    return text


# --------------------------------------------------------------------------- #
# .carlegid/sandbox.yaml
# --------------------------------------------------------------------------- #

def _flag(value: Any, name: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"sandbox.yaml: {name} must be true or false")
    return value


def _setup(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    lines = value.splitlines() if isinstance(value, str) else value
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        raise ValueError("sandbox.yaml: setup must be a list of commands (or one block of lines)")
    commands = tuple(line.strip() for line in lines if line.strip() and not line.strip().startswith("#"))
    if len(commands) > MAX_SETUP or any(len(command) > MAX_SETUP_CHARS for command in commands):
        raise ValueError(f"sandbox.yaml: at most {MAX_SETUP} setup commands of {MAX_SETUP_CHARS} characters")
    return commands


def _variables(value: Any) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict) or len(value) > MAX_VARIABLES:
        raise ValueError(f"sandbox.yaml: env must be a mapping of at most {MAX_VARIABLES} variables")
    pairs = []
    for key, raw in value.items():
        name = str(key)
        if not VARIABLE.match(name) or SECRET_ENV.search(name) or name in RESERVED \
                or not isinstance(raw, (str, int, float, bool)):
            raise ValueError(f"sandbox.yaml: the variable {name[:64]} is not allowed (a plain name with a text value; "
                             "never a secret, nor one the container sets itself)")
        pairs.append((name, str(raw)))
    return tuple(sorted(pairs))


def mount_problem(path: Path, project: Path, toolchains: list[Path]) -> str:
    """Why a read-only mount is refused ("" = allowed): what bubblewrap would not show either."""
    home = Path(os.path.realpath(Path.home()))
    if path == Path(path.anchor) or _under(home, path):
        return "the root, your home folder or a folder that holds it"
    # the host's sockets (/run: docker.sock, the buses, /run/user) and its kernel views (/proc/<pid>/root is the
    # host's file system, /dev its devices): a container with one of them is no longer isolated
    if any(_under(path, Path(os.path.realpath(folder))) for folder in (*RUN_FOLDERS, "/proc", "/sys", "/dev")):
        return "a socket, device or process folder of this computer (never mounted)"
    inside_home = _under(path, home)
    parts = path.relative_to(home).parts if inside_home else path.parts
    if any(part in NEVER_WRITABLE_PARTS or part in SECRET_FOLDERS for part in parts):
        return "keys and credentials are never mounted"
    if _under(path, project):
        return ""
    if inside_home:
        return "" if any(_under(path, tool) for tool in toolchains) else \
            "inside your home folder (add it to agent.sandbox_toolchains to allow it)"
    if any(_under(path, Path(hidden)) for hidden in DEFAULT_HIDDEN_PATHS):
        return "an external disk (hidden from the sandbox)"
    return ""


def _mounts(value: Any, project: Path, toolchains: list[Path]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if value is None:
        return (), ()
    if not isinstance(value, list) or len(value) > MAX_MOUNTS or not all(isinstance(item, str) for item in value):
        raise ValueError(f"sandbox.yaml: mounts must be a list of at most {MAX_MOUNTS} folders")
    allowed: list[str] = []
    refused: list[str] = []
    for raw in value:
        text = os.path.expanduser(raw.strip())
        path = Path(text) if os.path.isabs(text) else project / text
        if not path.exists():
            refused.append(f"{raw}: not found")
            continue
        real = Path(os.path.realpath(path))
        problem = mount_problem(real, project, toolchains)
        if problem:
            refused.append(f"{raw}: {problem}")
        elif str(real) not in allowed:
            allowed.append(str(real))
    return tuple(allowed), tuple(refused)


def sandbox_file(project: Path, toolchains: Callable[[], list[Path]]) -> dict[str, Any] | None:
    """The checked content of .carlegid/sandbox.yaml (None = no file). ValueError: not usable."""
    text = _read(project / SANDBOX_FILE)
    if text is None:
        return None
    import yaml

    try:
        data = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError as exc:
        raise ValueError(f"sandbox.yaml is not valid YAML: {str(exc)[:200]}") from exc
    if not isinstance(data, dict):
        raise ValueError("sandbox.yaml must be a mapping (image, mounts, env, setup)")
    unknown = sorted(str(key) for key in data if key not in KEYS)
    if unknown:
        raise ValueError(f"sandbox.yaml: unknown key {', '.join(unknown)} (allowed: {', '.join(sorted(KEYS))})")
    mounts, refused = _mounts(data.get("mounts"), project, toolchains() if data.get("mounts") else [])
    image = _image(data["image"], "sandbox.yaml") if data.get("image") is not None else ""
    return {"image": image, "mounts": mounts, "refused": refused, "env": _variables(data.get("env")),
            "setup": _setup(data.get("setup")), "setup_network": _flag(data.get("setup_network"), "setup_network")}


def declaration(project: Path, default_image: str, toolchains: Callable[[], list[Path]] | None = None,
                engine_name: str = "podman") -> Declaration:
    """The project's declaration (an `error` when a file cannot be used: nothing of it is used then)."""
    project = Path(os.path.realpath(project))
    default = str(default_image or "").strip()
    try:
        image, build, file = devcontainer_image(project, engine_name)
        extra = sandbox_file(project, toolchains or list)
    except ValueError as exc:
        return Declaration(default, SOURCE_DEFAULT, error=str(exc)[:300])
    source = SOURCE_DEVCONTAINER if image else SOURCE_DEFAULT
    if not image and extra and extra["image"]:
        image, source, file = extra["image"], SOURCE_SANDBOX_FILE, str(SANDBOX_FILE)
    extra = extra or {"mounts": (), "refused": (), "env": (), "setup": (), "setup_network": False}
    if not image and not default:
        return Declaration("", SOURCE_DEFAULT, error="no image: the project declares none (.devcontainer/"
                           "devcontainer.json, .carlegid/sandbox.yaml) and agent.sandbox_container_image is empty")
    return Declaration(image or default, source, file, extra["mounts"], extra["env"], extra["setup"], build,
                       extra["refused"], setup_network=bool(extra["setup_network"] and extra["setup"]))


__all__ = ["Declaration", "declaration", "devcontainer_image", "mount_problem", "sandbox_file", "strip_jsonc"]
