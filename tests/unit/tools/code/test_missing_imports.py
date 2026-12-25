"""
A run_python script that uses a standard module it never imports gets the import, and is told so
(engine/tools/code/missing_imports.py): only harmless modules, only when nothing else can be meant.
"""

from __future__ import annotations

import ast
import asyncio
import sys

import pytest

from engine.tools.code.execution import RunPythonTool
from engine.tools.code.missing_imports import MODULES, add, missing


@pytest.mark.parametrize("code, names", [
    ("print(re.sub('a', 'b', 'aaa'))", ["re"]),
    ("def f(x):\n    return math.floor(x) + random.random()\nprint(f(2.5))", ["math", "random"]),
    ("import re\nprint(re.escape('.'), json.dumps({}))", ["json"]),
    ("print(math.pi)\nimport math\nprint(math.e)", ["math"]),            # imported below its first use
    ("def f():\n    return re.escape('.')\nprint(f())\nimport re, json\n", ["re"]),
])
def test_a_harmless_module_never_imported_is_found(code, names):
    assert missing(code) == names


@pytest.mark.parametrize("code", [
    "import re\nprint(re.escape('.'))",
    "import regex as re\nprint(re.escape('.'))",
    "print(re.escape('.'))\nimport regex as re",
    "def f():\n    print(re.escape('.'))\n    import re",     # a local name: a top-level import would not reach it
    "try:\n    import re\nexcept ImportError:\n    pass\nprint(re.escape('.'))",
    "from time import time\nprint(time.real)",
    "re = object()\nprint(re.escape)",
    "def f(re):\n    return re.escape",
    "for time in []:\n    print(time.time)",
    "with open('x') as json:\n    print(json.loads)",
    "try:\n    pass\nexcept ValueError as string:\n    print(string.digits)",
    "match [1]:\n    case [math]:\n        print(math.pi)",
    "match {}:\n    case {**math}:\n        print(math.pi)",
    "class random:\n    seed = 1\nprint(random.seed)",
    "def f():\n    global re\n    re.escape('.')",
    "if (time := 3):\n    print(time.time)",
    "from helpers import *\nprint(re.escape('.'))",
    "exec('import re')\nprint(re.escape('.'))",
    "try:\n    print(math.pi)\nexcept NameError:\n    print('none')",
    "print(datetime.now())",                         # the class is meant, not the module
    "print(re.no_such_name)",
    "print(re)\nprint(re.escape('.'))",              # the bare name: not only a module's attribute
    "print(re.escape('.')",                          # a syntax error: the run shows it
])
def test_nothing_is_added_on_any_doubt(code):
    assert add(code) == (code, "")


@pytest.mark.parametrize("module", ["os", "shutil", "subprocess", "sys", "socket", "pathlib", "urllib", "ctypes", "pickle",
                                    "importlib", "tempfile", "numpy"])
def test_a_module_that_reaches_files_processes_or_the_network_is_never_added(module):
    assert module not in MODULES


def test_the_import_goes_after_the_docstring_and_the_future_imports():
    code = '"""What it does."""\nfrom __future__ import annotations\n\nprint(math.pi)\n'
    changed, note = add(code)
    assert changed == '"""What it does."""\nfrom __future__ import annotations\nimport math\n\nprint(math.pi)\n'
    assert ast.get_docstring(ast.parse(changed)) == "What it does." and "import math" in note


@pytest.mark.parametrize("code", ["print(math.pi)", "#!/usr/bin/env python\n# note\nprint(math.pi)\n",
                                  '"""doc"""; print(math.pi)\n', '"""doc"""'
                                  '\n@property\ndef f(self):\n    return math.pi\n'])
def test_the_changed_script_always_parses(code):
    ast.parse(add(code)[0])


def _run(services, monkeypatch, arguments):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    monkeypatch.setattr(services.settings.agent, "python_executable", sys.executable)
    context = ToolContext(conversation_id="imports", model_name="m", services=services, emit=emit)
    tool = RunPythonTool()
    tool.set_repair_edits(True)
    return context, asyncio.run(tool.run(arguments, context))


def test_the_script_runs_and_the_result_says_what_was_added(services, monkeypatch):
    context, result = _run(services, monkeypatch, {"code": "print(re.sub('a', 'b', 'aaa'))"})
    assert result.ok and "bbb" in result.output and "before importing it: import re]" in result.output
    saved = next((context.workspace / "scripts").glob("*.py")).read_text(encoding="utf-8")
    assert saved.startswith("import re\n")                    # the saved script is the one that ran


def test_a_file_run_by_path_is_not_changed(services, monkeypatch):
    from engine.tools.framework.base import ToolContext

    context = ToolContext(conversation_id="imports", model_name="m", services=services, emit=None)
    (context.workspace / "mine.py").write_text("print(math.pi)\n", encoding="utf-8")
    _, result = _run(services, monkeypatch, {"path": "mine.py"})
    assert not result.ok and "NameError" in result.output and "Added at the top of the script" not in result.output
