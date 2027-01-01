"""
`carlegid-sdk tool new <name> --lang python|typescript` (docs/SDK_PLAN.md section 7): a folder with an MCP server
skeleton, its test, its instructions and `carlegid-tool.json`, the manifest `carlegid-sdk tool register` reads.

Nothing is installed, ever: the Python skeleton needs only the standard library and carlegid_sdk.tools; the
TypeScript one lists @modelcontextprotocol/sdk in package.json and the result names the command the owner may run
(installing an MCP library needs the owner's OK). A folder that exists and is not empty is never written into.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from carlegid_sdk import templates
from carlegid_sdk.version import __version__

LANGUAGES = ("python", "typescript")
MANIFEST = "carlegid-tool.json"
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
SDK_FOLDER = str(Path(__file__).resolve().parents[1])     # the folder holding carlegid_sdk (and carlegid_client)


@dataclass
class Scaffold:
    folder: Path
    language: str
    files: list[str] = field(default_factory=list)
    install: str = ""                  # the command the owner may run (empty: nothing to install)
    test: str = ""
    register: str = ""

    def summary(self) -> str:
        lines = [f"Created {self.folder} ({self.language}): {', '.join(self.files)}"]
        if self.install:
            lines.append(f"Nothing was installed. To install its packages (your choice, it downloads them): {self.install}")
        lines += [f"Test: {self.test}", f"Register in CarlEgid: {self.register}"]
        return "\n".join(lines)


def check_name(name: str) -> str:
    if not NAME.match(name or ""):
        raise ValueError("tool name: lowercase letters, digits, '-' or '_', starting with a letter (at most 40)")
    return name


def manifest(name: str, language: str) -> dict:
    """How CarlEgid starts the tool: command and args relative to its folder (made absolute when registered)."""
    if language == "python":
        start = {"command": "python", "args": ["server.py"]}
    else:
        start = {"command": "node", "args": ["dist/src/server.js"], "build": "npm install && npm run build"}
    return {"name": name, "language": language, "transport": "stdio", **start, "sdk": __version__}


def _files(name: str, language: str) -> dict[str, str]:
    values = {"name": name, "version": __version__, "sdk_folder": SDK_FOLDER}
    if language == "python":
        chosen = {"server.py": templates.PYTHON_SERVER, "test_server.py": templates.PYTHON_TEST,
                  "README.md": templates.PYTHON_README}
    else:
        chosen = {"package.json": templates.TS_PACKAGE, "tsconfig.json": templates.TS_CONFIG,
                  "src/tools.ts": templates.TS_TOOLS, "src/server.ts": templates.TS_SERVER,
                  "test/server.test.ts": templates.TS_TEST, "README.md": templates.TS_README,
                  ".gitignore": templates.TS_GITIGNORE}
    files = {path: text.format(**values) for path, text in chosen.items()}
    files[MANIFEST] = json.dumps(manifest(name, language), indent=2) + "\n"
    return files


def new_tool(name: str, language: str = "python", parent: str | Path = ".") -> Scaffold:
    """Writes the skeleton into <parent>/<name>; ValueError for a wrong name or language, FileExistsError when the
    folder exists and is not empty."""
    check_name(name)
    if language not in LANGUAGES:
        raise ValueError(f"language must be one of {', '.join(LANGUAGES)}")
    folder = Path(parent).expanduser().resolve() / name
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise FileExistsError(f"{folder} exists and is not empty: nothing written")
    files = _files(name, language)
    for relative, text in files.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    result = Scaffold(folder, language, sorted(files), register=f"carlegid-sdk tool register {folder} --project <code folder>")
    if language == "python":
        result.test = f'cd {folder} && python -m unittest discover -s . -p "test_*.py"'
    else:
        result.install = f"cd {folder} && npm install"
        result.test = f"cd {folder} && npm test"
    return result
