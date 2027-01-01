"""
Persistent Python kernel (run in the agent's environment, not in the engine).

It receives JSON requests one per line on stdin ({"code": "..."}), runs them in a
namespace that stays alive from one request to the next (like a notebook)
and answers with a marked line on stdout:

    @@CarlEgid@@{"ok": true, "stdout": "...", "result": "...", "error": null, "figures": [...]}

As in IPython, when the last statement is an expression its value is
shown. Open matplotlib figures are saved as PNG in the outputs/ folder
and then closed.

Usage:  python python_kernel.py <working_folder> [<current_folder>]
        current_folder: where the code runs (the open project), put first on sys.path so the project's own modules
        import directly, as run_python's PYTHONPATH does; default = the working folder. Figures always go to
        <working_folder>/outputs.
"""

import ast
import contextlib
import io
import json
import os
import sys
import traceback
from datetime import datetime

MARKER = "@@CarlEgid@@"
# Helper modules the session can import (carlegid_data.load for SPSS/Stata/SAS/MATLAB/R files), after everything else
PYLIB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")
MAX_REPR_CHARS = 4000
MAX_STDOUT_CHARS = 1_000_000          # head + tail of a huge output (the engine shows far less anyway)


def clean_text(text):
    """Text that can always be written as UTF-8 (lone surrogates from os.fsdecode / bad decoding are escaped)."""
    if not isinstance(text, str):
        return text
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    if len(text) > MAX_STDOUT_CHARS:
        half = MAX_STDOUT_CHARS // 2
        text = f"{text[:half]}\n[... {len(text) - 2 * half} characters omitted ...]\n{text[-half:]}"
    return text


def private_channels():
    """
    (requests, replies): the protocol gets its own copies of stdin/stdout. The user's code then sees /dev/null as
    stdin (input() can no longer eat the next request) and fd 1 goes to stderr, so a print through the real stdout
    (os.write(1, ...), a subprocess, a C library) can never be taken for, or split, a reply line.
    """
    requests = os.fdopen(os.dup(0), "r", encoding="utf-8", errors="replace")
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="backslashreplace")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    sys.stdin = open(os.devnull, encoding="utf-8")
    sys.stdout = io.TextIOWrapper(os.fdopen(1, "wb", closefd=False), encoding="utf-8", errors="backslashreplace",
                                  line_buffering=True)
    return requests, replies


def unused_path(path: str) -> str:
    """
    The path itself, or with a numeric suffix when it exists: figure numbers restart at 1 after plt.close("all"),
    so two cells within the same second would otherwise overwrite the first figure.
    """
    stem, extension = os.path.splitext(path)
    counter = 2
    while os.path.exists(path):
        path = f"{stem}_{counter}{extension}"
        counter += 1
    return path


def save_open_figures(outputs_dir: str) -> list[str]:
    """Saves and closes the open matplotlib figures; returns the paths of the PNG files."""
    if "matplotlib.pyplot" not in sys.modules:
        return []
    import matplotlib.pyplot as plt

    paths = []
    for number in plt.get_fignums():
        path = unused_path(os.path.join(outputs_dir, f"figure_{datetime.now():%Y%m%d_%H%M%S}_{number}.png"))
        plt.figure(number).savefig(path, dpi=130, bbox_inches="tight")
        paths.append(path)
    plt.close("all")
    return paths


def execute(code: str, namespace: dict) -> dict:
    """Runs the code; when the last statement is an expression it returns its value."""
    stdout = io.StringIO()
    result = None
    try:
        tree = ast.parse(code, mode="exec")
        last_expression = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stdout):
            exec(compile(tree, "<carlegid>", "exec"), namespace)
            if last_expression is not None:
                value = eval(compile(ast.Expression(last_expression.value), "<carlegid>", "eval"), namespace)
                if value is not None:
                    result = repr(value)[:MAX_REPR_CHARS]
        return {"ok": True, "stdout": stdout.getvalue(), "result": result, "error": None}
    except BaseException:  # noqa: BLE001 - SystemExit/KeyboardInterrupt of the user's code must be reported too
        return {"ok": False, "stdout": stdout.getvalue(), "result": None, "error": traceback.format_exc(limit=8)}


def main() -> None:
    workdir = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    current = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else workdir
    outputs_dir = os.path.join(workdir, "outputs")
    os.makedirs(outputs_dir, exist_ok=True)
    os.chdir(current)
    if current not in sys.path:
        sys.path.insert(0, current)           # the project's own modules import directly (as run_python's PYTHONPATH)
    os.environ.setdefault("MPLBACKEND", "Agg")
    if os.path.isdir(PYLIB_DIR) and PYLIB_DIR not in sys.path:
        sys.path.append(PYLIB_DIR)
    namespace = {"__name__": "__main__"}
    requests, replies = private_channels()
    for line in requests:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = execute(request.get("code", ""), namespace)
        try:
            reply["figures"] = save_open_figures(outputs_dir)
        except Exception as exc:  # a figure that cannot be saved must not break the session
            reply["figures"] = []
            reply["stdout"] += f"\n[figures not saved: {exc}]"
        reply = {key: clean_text(value) for key, value in reply.items()}
        replies.write(MARKER + json.dumps(reply, ensure_ascii=False) + "\n")
        replies.flush()


if __name__ == "__main__":
    main()
