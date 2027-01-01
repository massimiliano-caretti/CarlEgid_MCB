"""
Output parsers of the static checks (static_checks.py) and the Problem they produce: one function per tool, its
output -> [Problem]. A parser never decides that a run was clean: static_checks.py treats a failing run (non-zero exit)
with nothing readable in its output as "not verified", never as a clean result.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

ERROR, WARNING = "error", "warning"
RUFF_ERROR_CODES = ("E9", "F63", "F7", "F82")
GO_COMPILE_ERROR = re.compile(r"undefined:|cannot use|declared and not used|declared but not used|imported and not used|"
                              r"syntax error|expected |missing return|too many|not enough|mismatched types|"
                              r"invalid operation|cannot assign|redeclared|has no field or method|not a type")


@dataclass
class Problem:
    tool: str
    file: str                       # relative to the project root
    line: int
    code: str
    message: str
    severity: str                   # error | warning

    def key(self) -> tuple[str, str, str, str]:
        """Identity independent of the position (lines move when code is added above)."""
        return self.tool, self.file, self.code, re.sub(r"\b(line|row|col(umn)?) \d+", "", self.message).strip()

    def text(self) -> str:
        code = f" {self.code}" if self.code else ""
        return f"{self.file}:{self.line}: [{self.tool}{code}] {self.message}"

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Output parsers
# --------------------------------------------------------------------------- #

def parse_ruff(output: str, relative: str) -> list[Problem]:
    start = output.find("[")
    try:
        items = json.loads(output[start:]) if start >= 0 else []
    except ValueError:
        return []
    problems = []
    for item in items if isinstance(items, list) else []:
        code = str(item.get("code") or "")
        message = str(item.get("message") or "")
        error = not code or code.startswith(RUFF_ERROR_CODES) or message.startswith("SyntaxError")
        row = (item.get("location") or {}).get("row") or 0
        problems.append(Problem("ruff", relative, int(row), code or "syntax", message, ERROR if error else WARNING))
    return problems


LINE_COLUMN = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<message>.+)$")


def parse_pyflakes(output: str, relative: str) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = LINE_COLUMN.match(line.strip())
        if not match:
            continue
        message = match["message"].strip()
        error = bool(re.search(r"undefined name|syntax|unexpected|invalid|unindent|indent", message, re.IGNORECASE))
        problems.append(Problem("pyflakes", relative, int(match["line"]), "", message, ERROR if error else WARNING))
    return problems


def parse_eslint(output: str, relative: str) -> list[Problem]:
    start = output.find("[")
    try:
        results = json.loads(output[start:]) if start >= 0 else []
    except ValueError:
        return []
    problems = []
    for result in results if isinstance(results, list) else []:
        for item in result.get("messages") or []:
            message = str(item.get("message") or "")
            if not item.get("ruleId") and message.startswith("File ignored"):
                continue
            fatal = bool(item.get("fatal"))
            problems.append(Problem("eslint", relative, int(item.get("line") or 0), str(item.get("ruleId") or "parse"),
                                    message, ERROR if fatal else WARNING))
    return problems


GCC_STYLE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*(?P<level>error|warning|note|info|style):\s*"
                       r"(?P<message>.*?)(\s*\[(?P<code>SC\d+)\])?$")


def parse_shellcheck(output: str, relative: str) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = GCC_STYLE.match(line.strip())
        if not match:
            continue
        code = match["code"] or ""
        error = code.startswith("SC1") and match["level"] == "error"       # SC1xxx: the parser could not read it
        problems.append(Problem("shellcheck", relative, int(match["line"]), code, match["message"], ERROR if error else WARNING))
    return problems


def parse_bash_n(output: str, relative: str) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = re.search(r"line (\d+): (.+)$", line)
        if match:
            problems.append(Problem("bash", relative, int(match.group(1)), "syntax", match.group(2).strip(), ERROR))
    if not problems and output.strip():
        problems.append(Problem("bash", relative, 0, "syntax", output.strip().splitlines()[-1][:200], ERROR))
    return problems


def parse_node_check(output: str, relative: str) -> list[Problem]:
    if not output.strip():
        return []
    line_match = re.search(r":(\d+)\s*$", output.strip().splitlines()[0])
    message = next((line.strip() for line in output.splitlines() if re.match(r"\s*\w*Error:", line)), output.strip().splitlines()[-1])
    return [Problem("node", relative, int(line_match.group(1)) if line_match else 0, "syntax", message[:300], ERROR)]


def parse_gofmt(output: str, relative: str) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = LINE_COLUMN.match(line.strip())
        if match:
            problems.append(Problem("gofmt", relative, int(match["line"]), "syntax", match["message"].strip(), ERROR))
    return problems


TSC_LINE = re.compile(r"^(?P<file>[^\s(][^(]*)\((?P<line>\d+),(?P<col>\d+)\):\s*(?P<level>error|warning)\s+(?P<code>TS\d+):\s*"
                      r"(?P<message>.+)$")


def parse_tsc(output: str, cwd: Path, root: Path) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = TSC_LINE.match(line.strip())
        if match:
            problems.append(Problem("tsc", _relative_to(match["file"], cwd), int(match["line"]), match["code"],
                                    match["message"].strip(), ERROR if match["level"] == "error" else WARNING))
    return problems


MYPY_LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?:\s*(?P<level>error|warning|note):\s*(?P<message>.+?)"
                       r"(\s+\[(?P<code>[\w-]+)\])?$")


def parse_mypy(output: str, cwd: Path, root: Path) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = MYPY_LINE.match(line.strip())
        if match and match["level"] != "note":
            problems.append(Problem("mypy", _relative_to(match["file"], cwd), int(match["line"]), match["code"] or "",
                                    match["message"].strip(), ERROR if match["level"] == "error" else WARNING))
    return problems


def parse_go_vet(output: str, cwd: Path, root: Path) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        typecheck = text.startswith("vet: ")
        match = LINE_COLUMN.match(text[5:] if typecheck else text)
        if not match or not match["file"].endswith(".go"):
            continue
        message = match["message"].strip()
        error = typecheck or bool(GO_COMPILE_ERROR.search(message))
        problems.append(Problem("go vet", _relative_to(match["file"], cwd), int(match["line"]), "", message,
                                ERROR if error else WARNING))
    return problems


CARGO_SHORT = re.compile(r"^(?P<file>[^:\s][^:]*\.rs):(?P<line>\d+):(?P<col>\d+):\s*(?P<level>error|warning)"
                         r"(\[(?P<code>\w+)\])?:\s*(?P<message>.+)$")


def parse_cargo_check(output: str, cwd: Path, root: Path) -> list[Problem]:
    problems = []
    for line in output.splitlines():
        match = CARGO_SHORT.match(line.strip())
        if match:
            problems.append(Problem("cargo check", _relative_to(match["file"], cwd), int(match["line"]),
                                    match["code"] or "", match["message"].strip(),
                                    ERROR if match["level"] == "error" else WARNING))
    return problems


def _relative_to(name: str, cwd: Path) -> str:
    path = Path(name.strip())
    if path.is_absolute():
        try:
            return path.resolve().relative_to(cwd.resolve()).as_posix()
        except (ValueError, OSError):
            return path.as_posix()
    text = path.as_posix()
    return text[2:] if text.startswith("./") else text
