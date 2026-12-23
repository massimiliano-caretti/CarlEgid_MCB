"""
Registry of the language servers CarlEgid knows how to use (nothing is ever installed).

  LANGUAGES                 language id -> file extensions (the "server language": one server covers it)
  KNOWN_SERVERS             known servers in order of preference per language, with install hints
  language_for_path(path)   language of a file (None: no server language)
  language_id(path)         LSP languageId for didOpen ("typescriptreact", "cpp", ...)
  find_server(language, root, custom)  first available server (custom ones first) -> (ServerSpec, argv) | None
  detect_languages(root)    languages present in a project (bounded scan) -> {language: files}
  server_status(roots, custom)  availability per detected language, for Settings > Programming

A server is found on PATH, next to the engine/agent Python, in the project's node_modules/.bin and in the
usual per-user folders (~/.local/bin, ~/.cargo/bin, ~/go/bin, npm global, Mason). A server inside a project that
looks cloned or downloaded is used only after the user allowed it once for that project (local=False otherwise:
engine/coding/workspace/project_trust.py). Custom servers come from
agent.lsp_servers in config/settings.yaml:

    lsp_servers:
      mylang: {command: ["my-ls", "--stdio"], extensions: [".my"], language: mylang}
      python: {command: ["basedpyright-langserver", "--stdio"]}     # overrides the known Python servers
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core import foreign_dirs

MAX_SCANNED_FILES = 4000

# Server language -> extensions. One server instance per (project, server language).
LANGUAGES: dict[str, tuple[str, ...]] = {
    "python": (".py", ".pyi", ".pyw"),
    "typescript": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"),
    "go": (".go",),
    "rust": (".rs",),
    "c": (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".m", ".mm"),
    "java": (".java",),
    "csharp": (".cs",),
    "php": (".php",),
    "ruby": (".rb", ".rake"),
    "lua": (".lua",),
    "kotlin": (".kt", ".kts"),
    "swift": (".swift",),
    "zig": (".zig",),
    "bash": (".sh", ".bash"),
    "haskell": (".hs",),
    "ocaml": (".ml", ".mli"),
    "dart": (".dart",),
    "elixir": (".ex", ".exs"),
    "scala": (".scala", ".sc"),
    "julia": (".jl",),
}

LANGUAGE_IDS = {
    ".py": "python", ".pyi": "python", ".pyw": "python", ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".tsx": "typescriptreact", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascriptreact",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
    ".m": "objective-c", ".mm": "objective-cpp", ".cs": "csharp", ".rb": "ruby", ".rake": "ruby", ".sh": "shellscript",
    ".bash": "shellscript", ".kt": "kotlin", ".kts": "kotlin", ".hs": "haskell", ".ml": "ocaml", ".mli": "ocaml",
    ".ex": "elixir", ".exs": "elixir", ".sc": "scala", ".jl": "julia",
}


@dataclass
class ServerSpec:
    name: str                      # shown to the user and in the results ("lsp: pyright")
    language: str                  # server language (key of LANGUAGES)
    command: list[str]             # argv; command[0] is looked up on PATH / common folders
    install: str = ""              # how to install it (shown in Settings > Programming)
    extensions: tuple[str, ...] = ()
    init_options: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)     # answer to workspace/configuration
    custom: bool = False
    start_timeout_s: float = 0     # 0 = the manager's default (slow servers like jdtls get more)
    # Extra availability check besides the executable (e.g. a Julia package: `julia` alone is not the server)
    requires: Callable[[], bool] | None = field(default=None, repr=False, compare=False)

    def extensions_or_default(self) -> tuple[str, ...]:
        return self.extensions or LANGUAGES.get(self.language, ())


KNOWN_SERVERS: list[ServerSpec] = [
    ServerSpec("pyright", "python", ["pyright-langserver", "--stdio"], "npm install -g pyright  (or: pip install pyright)"),
    ServerSpec("basedpyright", "python", ["basedpyright-langserver", "--stdio"], "pip install basedpyright"),
    ServerSpec("pylsp", "python", ["pylsp"], "pip install python-lsp-server"),
    ServerSpec("jedi-language-server", "python", ["jedi-language-server"], "pip install jedi-language-server"),
    ServerSpec("typescript-language-server", "typescript", ["typescript-language-server", "--stdio"],
               "npm install -g typescript typescript-language-server"),
    ServerSpec("gopls", "go", ["gopls"], "go install golang.org/x/tools/gopls@latest"),
    ServerSpec("rust-analyzer", "rust", ["rust-analyzer"], "rustup component add rust-analyzer"),
    ServerSpec("clangd", "c", ["clangd", "--background-index"], "install clangd (e.g. apt install clangd / brew install llvm)"),
    ServerSpec("jdtls", "java", ["jdtls"], "install Eclipse JDT Language Server (e.g. brew install jdtls)",
               start_timeout_s=90),
    ServerSpec("csharp-ls", "csharp", ["csharp-ls"], "dotnet tool install --global csharp-ls"),
    ServerSpec("omnisharp", "csharp", ["omnisharp", "-lsp"], "install OmniSharp (github.com/OmniSharp/omnisharp-roslyn)",
               start_timeout_s=60),
    ServerSpec("intelephense", "php", ["intelephense", "--stdio"], "npm install -g intelephense"),
    ServerSpec("phpactor", "php", ["phpactor", "language-server"], "install phpactor (phpactor.readthedocs.io)"),
    ServerSpec("solargraph", "ruby", ["solargraph", "stdio"], "gem install solargraph"),
    ServerSpec("ruby-lsp", "ruby", ["ruby-lsp"], "gem install ruby-lsp"),
    ServerSpec("lua-language-server", "lua", ["lua-language-server"], "install lua-language-server (e.g. brew install lua-language-server)"),
    ServerSpec("kotlin-language-server", "kotlin", ["kotlin-language-server"], "install kotlin-language-server",
               start_timeout_s=60),
    ServerSpec("sourcekit-lsp", "swift", ["sourcekit-lsp"], "comes with the Swift toolchain (swift.org)"),
    ServerSpec("zls", "zig", ["zls"], "install zls (github.com/zigtools/zls)"),
    ServerSpec("bash-language-server", "bash", ["bash-language-server", "start"], "npm install -g bash-language-server"),
    ServerSpec("haskell-language-server", "haskell", ["haskell-language-server-wrapper", "--lsp"], "ghcup install hls"),
    ServerSpec("ocamllsp", "ocaml", ["ocamllsp"], "opam install ocaml-lsp-server"),
    ServerSpec("dart", "dart", ["dart", "language-server", "--protocol=lsp"], "comes with the Dart SDK"),
    ServerSpec("elixir-ls", "elixir", ["elixir-ls"], "install elixir-ls (github.com/elixir-lsp/elixir-ls)"),
    ServerSpec("metals", "scala", ["metals"], "cs install metals"),
    # LanguageServer.jl runs inside Julia: available only when the package is in the user's default environment; its
    # first start indexes the environment's packages (SymbolServer), hence the long start time
    ServerSpec("LanguageServer.jl", "julia",
               ["julia", "--startup-file=no", "--history-file=no", "--color=no", "-e",
                "using LanguageServer; runserver()"],
               "julia -e 'using Pkg; Pkg.add(\"LanguageServer\")'", start_timeout_s=180,
               requires=lambda: _julia_package("LanguageServer")),
]


def _julia_package(name: str) -> bool:
    try:
        from engine.domains.computing.julia.runtime import available_packages
        return name in available_packages()
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# Languages of files and projects
# --------------------------------------------------------------------------- #

_EXTENSION_LANGUAGE = {ext: language for language, extensions in LANGUAGES.items() for ext in extensions}


def language_for_path(path: Path | str, custom: dict[str, Any] | None = None) -> str | None:
    suffix = Path(path).suffix.lower()
    for name, spec in custom_servers(custom).items():
        if suffix in spec.extensions:
            return spec.language
    return _EXTENSION_LANGUAGE.get(suffix)


def language_id(path: Path | str) -> str:
    suffix = Path(path).suffix.lower()
    return LANGUAGE_IDS.get(suffix) or _EXTENSION_LANGUAGE.get(suffix) or suffix.lstrip(".") or "plaintext"


def detect_languages(root: Path | str, custom: dict[str, Any] | None = None) -> dict[str, int]:
    """{server language: number of files} of the project (bounded scan, dependencies and caches skipped)."""
    root = Path(root)
    counts: dict[str, int] = {}
    scanned = 0
    if not root.is_dir():
        return counts
    for directory, folders, files in foreign_dirs.walk(root):
        folders[:] = [f for f in folders if f not in IGNORED_DIRS and not f.startswith(".")]
        for name in files:
            scanned += 1
            if scanned > MAX_SCANNED_FILES:
                return counts
            language = language_for_path(name, custom)
            if language:
                counts[language] = counts.get(language, 0) + 1
    return counts


# --------------------------------------------------------------------------- #
# Finding executables
# --------------------------------------------------------------------------- #

def _common_folders(root: Path | None, local: bool = True) -> list[Path]:
    home = Path.home()
    folders = []
    if root is not None and local:
        folders.append(Path(root) / "node_modules" / ".bin")
    folders += [Path(sys.executable).parent]
    env_python = os.environ.get("CARLEGID_AGENT_PYTHON")
    if env_python:
        folders.append(Path(env_python).parent)
    folders += [home / ".local" / "bin", home / ".cargo" / "bin", home / "go" / "bin", home / ".npm-global" / "bin",
                home / ".local" / "share" / "nvim" / "mason" / "bin", home / ".dotnet" / "tools", home / ".ghcup" / "bin",
                home / ".bun" / "bin", home / ".deno" / "bin", Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    gopath = os.environ.get("GOPATH")
    if gopath:
        folders.append(Path(gopath) / "bin")
    return folders


def find_executable(name: str, root: Path | None = None, extra_folders: list[Path] | None = None,
                    local: bool = True) -> str | None:
    """
    Absolute path of the executable (PATH first, then the usual per-user folders); None when missing.
    local=False: never a program inside the project `root` (its node_modules/.bin, or a PATH entry pointing into it):
    a cloned/downloaded project the user did not trust (engine/coding/workspace/project_trust.py).
    """
    from engine.coding.workspace.project_trust import is_project_local

    def usable(path: str) -> bool:
        return local or not is_project_local(path, root)

    if os.path.isabs(name):
        return name if os.access(name, os.X_OK) and usable(name) else None
    found = shutil.which(name)
    if found and usable(found):
        return found
    for folder in [*(extra_folders or []), *_common_folders(root, local)]:
        for candidate in (folder / name, folder / f"{name}.cmd", folder / f"{name}.exe"):
            if candidate.is_file() and os.access(candidate, os.X_OK) and usable(str(candidate)):
                return str(candidate)
    return None


def custom_servers(custom: dict[str, Any] | None) -> dict[str, ServerSpec]:
    """agent.lsp_servers entries as ServerSpecs (invalid entries are ignored)."""
    result: dict[str, ServerSpec] = {}
    for name, raw in (custom or {}).items():
        if not isinstance(raw, dict):
            continue
        command = raw.get("command")
        if isinstance(command, str):
            command = command.split()
        if not command or not all(isinstance(part, str) for part in command):
            continue
        try:
            language = str(raw.get("language") or name)
            extensions = tuple(str(e if str(e).startswith(".") else f".{e}").lower() for e in raw.get("extensions") or ())
            result[str(name)] = ServerSpec(str(raw.get("name") or name), language, list(command),
                                           str(raw.get("install") or ""), extensions, dict(raw.get("init_options") or {}),
                                           dict(raw.get("settings") or {}), custom=True,
                                           start_timeout_s=float(raw.get("start_timeout_s") or 0))
        except (TypeError, ValueError):                 # e.g. start_timeout_s: "slow", extensions: 5
            continue
    return result


def candidates(language: str, custom: dict[str, Any] | None = None) -> list[ServerSpec]:
    """Servers for the language in order of preference: custom ones first."""
    own = [spec for spec in custom_servers(custom).values() if spec.language == language]
    return own + [spec for spec in KNOWN_SERVERS if spec.language == language]


def find_server(language: str, root: Path | None = None, custom: dict[str, Any] | None = None,
                local: bool = True) -> tuple[ServerSpec, list[str]] | None:
    """First available server for the language: (spec, argv with the absolute executable); local: see find_executable."""
    for spec in candidates(language, custom):
        executable = find_executable(spec.command[0], root, local=local)
        if spec.language == "julia" and not executable and spec.command[0] == "julia":
            from engine.domains.computing.julia.runtime import find_julia
            executable = find_julia() or None              # juliaup's folders are not always on the PATH
        if executable and (spec.requires is None or spec.requires()):
            return spec, [executable, *spec.command[1:]]
    return None


def server_status(roots: list[Path | str], custom: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """
    For the languages of the given projects: which server would be used, or how to install one.
    [{"language", "files", "available": bool, "server", "path", "install": [hints], "projects": [names]}]
    """
    languages: dict[str, dict[str, Any]] = {}
    for root in roots:
        for language, count in detect_languages(Path(root), custom).items():
            entry = languages.setdefault(language, {"language": language, "files": 0, "projects": []})
            entry["files"] += count
            entry["projects"].append(Path(root).name)
    result = []
    for language, entry in sorted(languages.items(), key=lambda item: -item[1]["files"]):
        options = candidates(language, custom)
        found = None
        for root in roots:
            # the server that would really be used: one inside an untrusted project is not (project_trust.py)
            found = find_server(language, Path(root), custom, local=_local_allowed(root))
            if found:
                break
        entry.update({
            "available": found is not None,
            "server": found[0].name if found else "",
            "path": found[1][0] if found else "",
            "install": [] if found else [f"{spec.name}: {spec.install}" for spec in options if spec.install][:3],
        })
        result.append(entry)
    return result


def _local_allowed(root: Path | str) -> bool:
    try:
        from engine.coding.workspace.project_trust import local_tools_allowed
        return local_tools_allowed(root)
    except Exception:                                   # never the project's program when unsure
        return False


def all_servers(custom: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every known (and custom) server with its availability (no project needed)."""
    specs = list(custom_servers(custom).values()) + KNOWN_SERVERS
    rows = []
    for spec in specs:
        path = find_executable(spec.command[0])
        rows.append({"name": spec.name, "language": spec.language, "available": bool(path), "path": path or "",
                     "install": spec.install, "custom": spec.custom})
    return rows
