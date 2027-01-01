"""What a sandboxed run sees: the binds of the workspace, toolchains and caches, hidden secrets."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass

from engine.core import temporary_scope
from engine.sandbox.core import program_binds
from engine.sandbox.core.profiles import PROFILE_OFF, PROFILE_TASK, PURPOSE_INSTALL, normalize_profile
from engine.sandbox.core.detection import _warn_once, install_hint
from engine.sandbox.core import detection as _detection_module   # patched names: read at call time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.sandbox.core.limits import ResourceLimits

# Folders where the libraries save caches and models (writable inside the "workspace" profile)
WRITABLE_HOME_CACHES = (".cache", ".u2net", ".keras", ".torch", ".matplotlib", ".config/matplotlib")

# "task" profile: download caches of the package managers and of the model libraries (read-write; only existing ones
# are bound). Only the cache folders themselves: never the programs, configuration, init scripts or credentials that
# live next to them (~/.cargo/bin, ~/.cargo/credentials.toml, ~/.m2/settings.xml, ~/.gradle/init.d,
# ~/.gradle/gradle.properties, ~/.npm/_npx, ~/.yarn/bin...), which the host would run or trust later.
DEFAULT_CACHE_ALLOWLIST = (
    "~/.cache/pip", "~/.cache/uv", "~/.cache/pypoetry", "~/.cache/pdm", "~/.npm/_cacache", "~/.cache/yarn",
    "~/.yarn/berry/cache", "~/.local/share/pnpm/store", "~/.cache/pnpm", "~/.cargo/registry", "~/.cargo/git",
    "~/.m2/repository", "~/.gradle/caches", "~/.gradle/wrapper/dists", "~/.nuget/packages", "~/go/pkg/mod",
    "~/.cache/go-build", "~/.cache/huggingface", "~/.cache/torch", "~/.u2net", "~/.keras", "~/.cache/matplotlib",
    "~/.cache/ms-playwright", "~/.cache/deno", "~/.bun/install/cache", "~/.cache/bazel", "~/.ccache", "~/.cache/ccache",
)
# A configured cache entry that is a whole tool folder becomes its cache sub-folders (older settings listed them whole)
CACHE_SUBFOLDERS = {
    ".cargo": ("registry", "git"), ".m2": ("repository",), ".gradle": ("caches", "wrapper/dists"), ".npm": ("_cacache",),
    ".yarn": ("berry/cache",), ".nuget": ("packages",), ".local/share/pnpm": ("store",), ".bun": ("install/cache",),
}
# Never bound read-write, whatever the settings say: program/configuration folders, key stores, containers of HOME
NEVER_WRITABLE_NAMES = {"bin", "sbin", "libexec", "etc", "init.d"}
NEVER_WRITABLE_PARTS = {".ssh", ".gnupg", ".pki", ".password-store", "keyrings", "init.d"}
NEVER_WRITABLE_CONTAINERS = {".local", ".local/share", ".config"}
# "task" profile: toolchains installed in HOME (read-only; only existing ones are bound)
DEFAULT_TOOLCHAINS = (
    "~/miniforge3", "~/miniconda3", "~/anaconda3", "~/mambaforge", "~/micromamba", "~/.pyenv", "~/.local/bin",
    "~/.local/lib", "~/.cargo/bin", "~/.local/share/uv", "~/.local/share/fnm", "~/.nvm", "~/.volta", "~/.rustup", "~/.sdkman",
    "~/.deno", "~/.bun", "~/go/bin", "~/sdk", "~/.dotnet", "~/.juliaup", "~/.julia", "~/.ghcup", "~/.cabal",
    "~/.rbenv", "~/.gem", "~/.elan", "~/.opam", "~/.nix-profile", "~/.local/share/mise", "~/.asdf",
)
# Mount points of external disks, hidden in the task profile (the project is bound again when it lives there)
DEFAULT_HIDDEN_PATHS = ("/media", "/mnt", "/run/media")
# The Unix sockets that resolve names or reach system services from outside a network namespace: a run without
# network never sees them (a name asked of systemd-resolved, avahi or nscd is a DNS query that leaves this computer,
# a channel a program could hide data in; the system bus reaches resolved too)
RESOLVER_PATHS = ("/run/systemd/resolve", "/run/dbus", "/run/avahi-daemon", "/run/nscd")


def resolver_masks() -> list[str]:
    """bwrap options that cover RESOLVER_PATHS with an empty tmpfs (the folders that exist here)."""
    masks: list[str] = []
    for path in RESOLVER_PATHS:
        real = os.path.realpath(path)
        if os.path.isdir(real) and real not in masks:
            masks += ["--tmpfs", real]
    return masks


# Host IPC: the sockets of the host's services live under /run (/var/run links there): the container engines
# (docker.sock, podman: a container with the host's root mounted is a full escape), the system and session D-Bus,
# systemd, snapd, cups, and the user's runtime folder (ssh-agent, gpg-agent, keyring, pulse/pipewire, wayland). A
# read-only bind does not stop a connect(), so a sandbox sees no host /run at all: an empty tmpfs. The one file a run
# WITH network needs there, the resolver configuration /etc/resolv.conf points to, is bound back read-only (the file
# alone: never the resolver's sockets beside it).
RUN_FOLDERS = ("/run", "/var/run")
# Variables that point at host IPC (a socket, a bus, a display, the runtime folder): never inside a sandbox. Outside
# it they stay (systemd-run --user, which wraps bubblewrap for the limits, finds the user manager through
# XDG_RUNTIME_DIR): bubblewrap's --unsetenv removes them for the program only
SOCKET_ENV = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS", "SSH_AUTH_SOCK",
              "SSH_AGENT_PID", "GPG_AGENT_INFO", "GNOME_KEYRING_CONTROL", "DOCKER_HOST", "CONTAINER_HOST", "CONTAINER_CONNECTION",
              "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SESSION_MANAGER", "AT_SPI_BUS_ADDRESS",
              "PULSE_SERVER", "PIPEWIRE_REMOTE", "PIPEWIRE_RUNTIME_DIR", "NOTIFY_SOCKET", "LISTEN_FDS", "LISTEN_PID",
              "LISTEN_FDNAMES", "VSCODE_IPC_HOOK", "VSCODE_IPC_HOOK_CLI")
SOCKET_ENV_PATTERN = re.compile(r"(_SOCK|_SOCKET|_BUS_ADDRESS|_IPC_HOOK|_IPC_HOOK_CLI)$", re.IGNORECASE)


def is_socket_variable(name: str) -> bool:
    """The variable points at host IPC (SOCKET_ENV, or a name ending in _SOCK / _SOCKET / _BUS_ADDRESS...)."""
    return name in SOCKET_ENV or bool(SOCKET_ENV_PATTERN.search(name))


def resolver_config_binds(conf: str = "/etc/resolv.conf") -> list[str]:
    """The file /etc/resolv.conf points to, when it lives under /run (systemd-resolved's stub), bound read-only."""
    real = os.path.realpath(conf)
    runs = [Path(os.path.realpath(folder)) for folder in RUN_FOLDERS]
    if os.path.isfile(real) and any(_under(Path(real), run) for run in runs):
        return ["--ro-bind", real, real]
    return []


def host_ipc_masks(network: bool) -> list[str]:
    """bwrap options that hide the host's /run (an empty tmpfs); with network, its resolver file bound back."""
    masks: list[str] = []
    for folder in RUN_FOLDERS:
        real = os.path.realpath(folder)
        if os.path.isdir(real) and real not in masks:
            masks += ["--tmpfs", real]
    return masks + (resolver_config_binds() if network and masks else [])


# Under /run only the external disks' mount points may be bound back (a project on a USB disk): any other approved
# folder there (/run/user/<uid>, /run, /run/dbus...) would carry the host's sockets back in, read-only or not
RUN_BINDABLE = ("/run/media",)


def ipc_free(paths: list[Path]) -> list[Path]:
    """The approved folders that bring no host IPC back: those under /run (except RUN_BINDABLE) are left out."""
    runs = [Path(os.path.realpath(folder)) for folder in RUN_FOLDERS]
    allowed = [Path(os.path.realpath(folder)) for folder in RUN_BINDABLE]
    kept = []
    for path in paths:
        real = Path(os.path.realpath(path))
        if any(_under(real, run) for run in runs) and not any(_under(real, ok) and real != ok for ok in allowed):
            _warn_once(f"ipc-bind:{real}", f"sandbox: {real} is not bound (the host's /run stays hidden: its sockets)")
            continue
        kept.append(path)
    return kept


def unset_arguments(secrets: bool = True) -> list[str]:
    """bwrap --unsetenv for every host-IPC variable (even when not set here: a caller's extra variables reach the
    program through the same environment) and, with `secrets`, every secret-looking one (the task profile)."""
    arguments: list[str] = []
    for name in sorted(set(os.environ) | set(SOCKET_ENV)):
        if is_socket_variable(name) or (secrets and SECRET_ENV.search(name)):
            arguments += ["--unsetenv", name]
    return arguments


SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_AUTH\b|^SSH_AUTH_SOCK$|"
                        r"^DBUS_SESSION_BUS_ADDRESS$|^GPG_AGENT_INFO$|^KRB5CCNAME$)", re.IGNORECASE)
# Secret-looking variables a host call (plan_for isolate=False) keeps, by the reason it needs the host
# (call_sandbox: git remotes, system packages, process control, sudo of the impact) or by its purpose (installs)
HOST_SECRETS = {
    "git_remote": r"^(SSH_AUTH_SOCK|SSH_AGENT_PID|GPG_AGENT_INFO|GIT_|GH_TOKEN|GITHUB_TOKEN|GITLAB_TOKEN|GITEA_TOKEN|"
                  r"BITBUCKET_TOKEN|CODEBERG_TOKEN)",
    "package_install": r"^(NPM_|NODE_AUTH_TOKEN|PIP_|UV_|POETRY_|PDM_|CARGO_REGISTR|CONDA_|MAMBA_|NUGET_|GRADLE_|MAVEN_|"
                       r"COMPOSER_AUTH|HF_TOKEN|HUGGING_FACE|TWINE_)",
}


def host_secret_pattern(reasons: list[str] | None, purpose: str) -> re.Pattern | None:
    """The secret-looking variables a host call keeps (None = none): its reasons, plus the registries for installs."""
    keys = list(reasons or []) + (["package_install"] if purpose == PURPOSE_INSTALL else [])
    patterns = [HOST_SECRETS[key] for key in dict.fromkeys(keys) if key in HOST_SECRETS]
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE) if patterns else None


def _container_arguments(runtime: str, image: str, workspace: Path, writable: list[Path], readable: list[Path], cwd: Path,
                         network: bool, gpu: bool, agent: Any = None, scratch: Path | None = None,
                         limits: "ResourceLimits | None" = None) -> list[str]:
    """`<runtime> run` arguments equivalent to the task profile (the container backend: container.py)."""
    from engine.sandbox.core.container import container_arguments

    return container_arguments(runtime, image, workspace, writable, readable, cwd, network, gpu, agent=agent,
                               scratch=scratch, limits=limits)


# ---------------------------------------------------------------------------
# bubblewrap command lines
# ---------------------------------------------------------------------------

def _existing(paths: list[str | Path]) -> list[Path]:
    found = []
    for raw in paths:
        path = Path(os.path.expanduser(str(raw)))
        if path.exists():
            found.append(Path(os.path.realpath(path)))
    return found


def _under(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


# Folders next to a bin folder that its programs need (shared libraries, modules, helper programs)
PREFIX_LIBRARY_DIRS = ("lib", "lib64", "libexec")
# A prefix with one of these is a self-contained environment (conda / venv / pyenv version): bound whole
ENVIRONMENT_MARKERS = ("conda-meta", "pyvenv.cfg")


def _bin_folder_binds(bin_dir: Path, home: Path) -> list[Path]:
    """
    What a bin folder of HOME needs: the bin folder and its library folders (~/tools/node/bin -> bin + lib), the
    whole prefix only for a self-contained environment. Never the parent as a whole: ~/.local/bin must not expose
    ~/.local/share (keyrings, mail, Trash...).
    """
    prefix = bin_dir.parent
    if prefix == home or not _under(prefix, home):
        return [bin_dir]
    if any((prefix / marker).exists() for marker in ENVIRONMENT_MARKERS):
        return [prefix]
    return [bin_dir, *[prefix / name for name in PREFIX_LIBRARY_DIRS if (prefix / name).is_dir()]]


def home_toolchains(python: Path | None = None, extra: list[str] | None = None) -> list[Path]:
    """Read-only folders of HOME the sandboxed code needs to run at all (interpreters, compilers, CLI tools)."""
    home = Path(os.path.realpath(Path.home()))
    found = _existing([*DEFAULT_TOOLCHAINS, *(extra or [])])
    for entry in os.environ.get("PATH", "").split(os.pathsep):         # e.g. ~/tools/node/bin -> bin + lib
        if not entry:
            continue
        real = Path(os.path.realpath(os.path.expanduser(entry)))
        if _under(real, home) and real != home and real.exists():
            found += _bin_folder_binds(real, home) if real.name == "bin" else [real]
    for executable in (python, Path(sys.executable)):
        if executable:
            real = Path(os.path.realpath(os.path.expanduser(str(executable))))
            if not _under(real.parent, home) or real.parent == home:
                continue
            found += _bin_folder_binds(real.parent, home) if real.parent.name == "bin" else [real.parent]
    # The programs CarlEgid finds (program_binds.py): the targets of the links in the bound bin folders
    # (~/.local/bin/blender -> ~/.local/opt/blender/...) and program_paths' folders, read-only
    private = program_binds.private_roots(home)
    for folder in [path for path in found if path.name == "bin"]:
        found += program_binds.link_binds(folder, home, private)
    for folder in program_binds.program_dirs():
        found += program_binds.folder_binds(Path(os.path.realpath(folder)), home, private)
    # The engine's own code (the python session kernel and the debug helpers live there; never the data folder)
    found.append(Path(__file__).resolve().parents[2])
    unique: list[Path] = []
    prefixes: list[str] = []                    # strings: Path.is_relative_to costs ms over this many paths
    for path in sorted(set(found), key=lambda p: len(p.parts)):
        text = str(path)
        if not any(text == kept or text.startswith(kept + os.sep) for kept in prefixes):
            unique.append(path)
            prefixes.append(text.rstrip(os.sep))
    return unique


def cache_paths(entries: list[str] | tuple[str, ...] | None) -> list[Path]:
    """
    The existing read-write cache folders of the task profile for these allowlist entries (defaults when empty):
    whole tool folders become their cache sub-folders; HOME, program, configuration and key folders are dropped.
    """
    home = Path(os.path.realpath(Path.home()))
    expanded: list[str] = []
    for raw in entries or DEFAULT_CACHE_ALLOWLIST:
        text = str(raw or "").strip()
        if not text:
            continue
        relative = text[2:].strip("/") if text.startswith("~/") else ""
        subfolders = CACHE_SUBFOLDERS.get(relative)
        expanded += [f"~/{relative}/{sub}" for sub in subfolders] if subfolders else [text]
    result = []
    for path in _existing(expanded):
        if path == home or path == Path(path.anchor) or _under(home, path):
            continue
        parts = path.relative_to(home).parts if _under(path, home) else path.parts
        if path.name in NEVER_WRITABLE_NAMES or any(part in NEVER_WRITABLE_PARTS for part in parts) \
                or (_under(path, home) and "/".join(parts) in NEVER_WRITABLE_CONTAINERS):
            continue
        result.append(path)
    return result


def tmp_arguments(tmp: Path | None, option: str = "--bind") -> list[str]:
    """
    /tmp and /var/tmp of a run: the chat's own persistent folder (chat_tmp.py) when the plan has one, else empty
    tmpfs ones (helpers and runs outside a chat). `option`: the bind option of the backend.
    """
    if tmp is None:
        return ["--tmpfs", "/tmp", "--tmpfs", "/var/tmp"]
    from engine.sandbox.core.chat_tmp import MOUNTS

    return [part for sub, target in MOUNTS for part in (option, str(tmp / sub), target)]


def _binds(arguments: list[str], option: str, paths: list[Path]) -> None:
    for path in paths:
        arguments += [option, str(path), str(path)]


def _task_arguments(bwrap: str, workspace: Path, writable: list[Path], readable: list[Path], cwd: Path,
                    network: bool, gpu: bool, agent: Any = None, scratch: Path | None = None,
                    limited: Path | None = None, tmp: Path | None = None) -> list[str]:
    home = Path(os.path.realpath(Path.home()))
    arguments = [bwrap, "--ro-bind", "/", "/"]
    # the GPU's devices: the host's /dev, but its shared memory (other programs' segments) replaced by a private one
    arguments += ["--dev-bind", "/dev", "/dev", "--tmpfs", "/dev/shm"] if gpu else ["--dev", "/dev"]
    arguments += ["--proc", "/proc", *tmp_arguments(tmp)]       # the chat's own /tmp (chat_tmp.py)
    arguments += host_ipc_masks(network)            # no host /run (sockets, buses, /run/user): before every bind
    for hidden in _existing(list(getattr(agent, "sandbox_hidden_paths", None) or DEFAULT_HIDDEN_PATHS)):
        if hidden != Path("/") and not _under(home, hidden):
            arguments += ["--tmpfs", str(hidden)]
    arguments += ["--tmpfs", str(home)]
    toolchains = home_toolchains(getattr(agent, "python_executable", None), list(getattr(agent, "sandbox_toolchains", None) or []))
    # a temporary chat's run never writes the user's real caches (its own are in its tmp/, temporary_scope)
    caches = [] if temporary_scope.active() else cache_paths(list(getattr(agent, "sandbox_cache_allowlist", None) or []))
    rw = [workspace, *([scratch] if scratch else []), *ipc_free(writable)]
    ro = [path for path in [*toolchains, *ipc_free(readable)] if not any(_under(path, w) for w in rw)]
    _binds(arguments, "--ro-bind", ro)
    _binds(arguments, "--bind", [c for c in caches if not any(_under(c, w) for w in rw)])
    _binds(arguments, "--bind", rw)
    if limited is not None and not network:
        # "limited" network: only the folder of the filtering proxy's socket (net_proxy.py), read-only
        arguments += ["--ro-bind", str(limited), str(limited)]
    bound = [*rw, *ro, *caches]
    # The folder a command starts in must exist inside. Never a folder that contains HOME or a bound path
    # ("/", "/home"...): it exists already (the root is bound read-only) and binding it again would cover the
    # hidden HOME and the binds above (HOME visible again, project and caches read-only)
    if cwd.exists() and not any(_under(cwd, path) for path in bound) \
            and not any(_under(path, cwd) for path in [home, *bound]) and ipc_free([cwd]):
        arguments += ["--ro-bind", str(cwd), str(cwd)]
    if not network:
        arguments += [*resolver_masks(), "--unshare-net"]
    arguments += ["--unshare-pid", "--die-with-parent", "--new-session", *unset_arguments()]
    arguments += ["--setenv", "HOME", str(home), "--setenv", "MPLCONFIGDIR", "/tmp/matplotlib",
                  "--setenv", "CARLEGID_SANDBOX", PROFILE_TASK, "--setenv", "CARLEGID_NETWORK",
                  "on" if network else ("limited" if limited is not None else "off")]
    if scratch:
        arguments += ["--setenv", "CARLEGID_SCRATCH", str(scratch)]
    arguments += ["--chdir", str(cwd)]
    return arguments


def _unique_dirs(paths: list[Path | str | None]) -> list[Path]:
    result: list[Path] = []
    for raw in paths:
        if not raw:
            continue
        path = Path(os.path.realpath(os.path.expanduser(str(raw))))
        if path == Path(path.anchor):
            continue                                            # never the root itself
        if path not in result:
            result.append(path)
    return result


def sandbox_prefix(mode: str, workspace: Path, extra_writable: list[Path] | None = None, cwd: Path | None = None, *,
                   network: bool | None = None, readable: list[Path] | None = None, gpu: bool | None = None,
                   agent: Any = None, scratch: Path | None = None, limits: "ResourceLimits | None" = None,
                   limited: Path | None = None, project: Path | None = None, tmp: Path | None = None) -> list[str]:
    """
    bwrap arguments to put before the command (empty list = no isolation: mode off, or bubblewrap unavailable,
    which is logged once and reported in Settings). cwd: starting folder (default workspace).
    network / gpu None: the profile's default (task: off; workspace: on). limited: folder of the limited network's
    proxy socket, bound read-only when the network is off (task profile with bubblewrap only; plan_for adds the relay).
    The task profile's backend (agent.sandbox_backend, container.select_backend): bubblewrap, a container (project:
    whose cache folder it mounts), or a refusal prefix that runs nothing when the chosen container is not ready.
    tmp: the chat's own /tmp folder (chat_tmp.py), bound at /tmp and /var/tmp; None = empty private ones.
    """
    profile = normalize_profile(mode)
    if profile == PROFILE_OFF:
        return []
    temporary = temporary_scope.current()               # a temporary chat: its tmp/ (TMPDIR and the caches) writable
    if temporary is not None:
        extra_writable = [*(extra_writable or []), Path(temporary.tmp_dir)]
    bwrap = _detection_module.bwrap_path()
    if profile == PROFILE_TASK:
        from engine.sandbox.core import container as _container

        use, refusal = _container.select_backend(agent)
        if use == _container.USE_REFUSED:
            _warn_once(f"container-refused:{refusal[:60]}", refusal)
            return _container.refusal_prefix(refusal)
        if use == _container.USE_CONTAINER:
            workspace = Path(workspace).resolve()
            writable = _unique_dirs(list(extra_writable or []))
            for path in writable:
                if not path.is_file():                          # an approved single file is bound as it is
                    path.mkdir(parents=True, exist_ok=True)
            return _container.container_arguments(
                _container.engine_for(agent), _container.image_of(agent), workspace, writable,
                _unique_dirs(list(readable or [])), Path(cwd or workspace).resolve(), network=bool(network), gpu=bool(gpu),
                agent=agent, scratch=scratch, limits=limits, cache=_container.cache_dir(project or workspace), tmp=tmp)
    if not bwrap:
        _warn_once("bwrap-missing", "bubblewrap not installed: the agent's code runs without file system isolation "
                                    f"(resource limits only). Install it: {install_hint()}")
        return []
    from engine.sandbox.core import seccomp                     # SEC-3: the filtered launcher of bubblewrap
    bwrap = seccomp.launcher(bwrap, bool(getattr(agent, "sandbox_seccomp", True)))
    workspace = Path(workspace).resolve()
    start = Path(cwd or workspace).resolve()
    writable = _unique_dirs(list(extra_writable or []))
    for path in writable:
        if not path.is_file():                                  # an approved single file is bound as it is
            path.mkdir(parents=True, exist_ok=True)
    if profile == PROFILE_TASK:
        if not _detection_module.bwrap_works():
            _warn_once("bwrap-broken", _detection_module.namespaces_warning())
            return []
        return _task_arguments(bwrap, workspace, writable, _unique_dirs(list(readable or [])), start,
                               network=bool(network), gpu=bool(gpu), agent=agent, scratch=scratch, limited=limited,
                               tmp=tmp)
    # "workspace" profile (compatibility): reads everything, writes in the chat folder, the project and the caches
    home = Path.home()
    arguments = [
        bwrap, "--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc",
        *(tmp_arguments(tmp)[:3] if tmp is not None else ["--tmpfs", "/tmp"]), *host_ipc_masks(network is not False),
        "--die-with-parent", "--unshare-pid",
    ]
    if network is False:
        arguments += [*resolver_masks(), "--unshare-net"]
    home_caches = [] if temporary_scope.active() else [(home / name) for name in WRITABLE_HOME_CACHES]
    paths = [workspace, *home_caches, *writable, *([scratch] if scratch else [])]
    for path in paths:
        if not path.is_file():
            path.mkdir(parents=True, exist_ok=True)
        arguments += ["--bind", str(path), str(path)]
    arguments += [*unset_arguments(secrets=False), "--setenv", "MPLCONFIGDIR", "/tmp/matplotlib", "--chdir", str(start)]
    return arguments
