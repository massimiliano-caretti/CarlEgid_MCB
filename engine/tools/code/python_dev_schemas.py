"""
Model-facing contract of python_dev and solution_search (engine/tools/code/python_dev/): descriptions, input schemas,
operation catalogues and annotations, kept here so the tool module holds only the behaviour.

Every statement is checked against python_dev.py (the handlers `_<action>`) and engine/coding/python_pack/runners.py.
Both tools join every request of a Python project's chat once offered: the descriptions stay compact and the
per-action detail lives in the catalogues (find_tools 'python_dev <action>').
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

ACTIONS = ("env", "types", "profile", "memory", "debug", "quality", "audit", "upgrade", "package", "notebook", "docs",
           "async", "coverage")
WHERE = ("all", "stackoverflow", "github", "pypi", "docs", "licence")
DEFAULT_DEBUG_COMMANDS = ["where", "pp {k: v for k, v in locals().items() if not k.startswith('__')}"]

# --------------------------------------------------------------------------- python_dev

PYTHON_DEV_DESCRIPTION = (
    "Python project tooling with the project's interpreter, sandboxed: env (status; changes ask, network), types "
    "(mypy / pyright), profile, memory (tracemalloc), debug (pdb at breakpoints), quality (complexity, dead code), "
    "audit (pip-audit, online), upgrade (pyupgrade diff), package (check, inspect, build; never uploads), notebook "
    "(to a new .py, lint), docs, async pitfalls, coverage. Details: find_tools 'python_dev <action>'. Tests: "
    "run_tests."
)

_PATHS = {"type": "array", "items": {"type": "string"}, "default": [],
          "description": "Files / folders in the project (empty: all); coverage: pytest arguments"}
_TARGET = {"type": "string", "description": "'script.py args', '-m module args' or a pytest id 'tests/t.py::test_x'"}


def _operation(values: tuple[str, ...], default: str, what: str, refused: bool = False) -> dict:
    """An action's operation argument: an enum only where run() refuses other values, else they mean the default."""
    if refused:
        return {"type": "string", "enum": list(values), "default": default, "description": what}
    return {"type": "string", "default": default, "description": f"{what} (others: {default})"}


def _spec(summary: str, properties: dict, required: tuple[str, ...] = ()) -> OperationSpec:
    return OperationSpec(summary, {"type": "object", "properties": properties, "required": list(required)})


_PROPERTIES = {
        "action": {"type": "string", "enum": list(ACTIONS), "description": "The job"},
        "operation": {"type": "string", "description": "env status|sync|lock|create|add|remove; types mypy|pyright; "
                                                       "profile cprofile|py-spy|scalene; package check|inspect|build; "
                                                       "notebook to_script|lint; docs coverage|build (first: when "
                                                       "omitted; types: mypy when installed)"},
        "paths": _PATHS,
        "target": {**_TARGET, "description": "profile / memory / debug: " + _TARGET["description"]},
        "packages": {"type": "array", "items": {"type": "string"}, "description": "env add / remove: requirements"},
        "python_version": {"type": "string", "description": "env create: e.g. '3.12'"},
        "strict": {"type": "boolean", "default": False, "description": "types: strict mode"},
        "breakpoints": {"type": "array", "items": {"type": "string"},
                        "description": "debug: 'file.py:12' or 'module.function'"},
        "commands": {"type": "array", "items": {"type": "string"}, "default": DEFAULT_DEBUG_COMMANDS,
                     "description": "debug: pdb commands at the first breakpoint (p expr, n, s, c, where; at most 40)"},
        "path": {"type": "string", "description": "package inspect: the .whl / .tar.gz; notebook: the .ipynb"},
        "output": {"type": "string", "description": "notebook to_script: the NEW .py (omitted: the notebook's name)"},
}
# the prompt's copy: short descriptions (the catalogue below keeps the detailed ones)
PYTHON_DEV_SCHEMA = {"type": "object", "required": ["action"], "properties": brief_properties(_PROPERTIES, {
    "action": "Action", "operation": "Sub-operation (catalogue)", "paths": "Files / folders (empty: all)",
    "target": "Script, -m module or pytest id", "packages": "env add/remove", "python_version": "env create",
    "strict": "types: strict", "breakpoints": "debug: 'file.py:12'", "commands": "debug: pdb commands",
    "path": "package / notebook file", "output": "to_script: new .py"})}

_DEV = _PROPERTIES
PYTHON_DEV_OPERATIONS = {
    "env": _spec("uv / poetry / pdm / pipenv / conda / pip: status with the pip check conflicts, or a change after "
                 "the user's explicit OK (network)", {
                     "operation": _operation(("status", "sync", "lock", "create", "add", "remove"), "status",
                                             "status, or a change: sync / lock / create / add / remove", refused=True),
                     "packages": _DEV["packages"], "python_version": _DEV["python_version"]}),
    "types": _spec("mypy (else pyright) problems, missing stubs (types-* packages), public functions without "
                   "annotations", {
                       "operation": {"type": "string",
                                     "description": "mypy or pyright (omitted or another value: mypy when installed, "
                                                    "else pyright)"},
                       "paths": _PATHS, "strict": _DEV["strict"]}),
    "profile": _spec("cProfile (or py-spy / scalene when installed) of a script, module or pytest id; the profile "
                     "file goes to outputs/", {
                         "operation": _operation(("cprofile", "py-spy", "scalene"), "cprofile", "The profiler"),
                         "target": _TARGET}, ("target",)),
    "memory": _spec("tracemalloc peak and the lines that allocated most", {"target": _TARGET}, ("target",)),
    "debug": _spec("pdb at the breakpoints, then the commands; returns the transcript", {
        "target": _TARGET, "breakpoints": _DEV["breakpoints"], "commands": _DEV["commands"]},
        ("target", "breakpoints")),
    "quality": _spec("Complexity over 5 (radon when installed, else from the AST), dead code (vulture when "
                     "installed), duplicated functions", {"paths": _PATHS}),
    "audit": _spec("pip-audit of requirements.txt / pyproject.toml (online advisory database)", {}),
    "upgrade": _spec("pyupgrade diff computed on copies and known library migrations (nothing written)",
                     {"paths": _PATHS}),
    "package": _spec("Publishing check of pyproject.toml, inspect a built package, or `python -m build` into dist/ "
                     "(network for the build backend; never uploaded)", {
                         "operation": _operation(("check", "inspect", "build"), "check",
                                                 "check / inspect (needs path) / build"),
                         "path": {"type": "string", "description": "inspect: the .whl / .tar.gz"}}),
    "notebook": _spec("Notebook to a NEW .py script inside the project or the working folder (an existing file is "
                      "never overwritten), or nbQA ruff lint (when installed)", {
                          "operation": _operation(("to_script", "lint"), "to_script", "to_script / lint"),
                          "path": {"type": "string", "description": "The .ipynb notebook"},
                          "output": _DEV["output"]}, ("path",)),
    "docs": _spec("Docstring coverage, or the MkDocs / Sphinx build (when installed) into outputs/", {
        "operation": _operation(("coverage", "build"), "coverage", "coverage / build"), "paths": _PATHS}),
    "async": _spec("asyncio / threading pitfalls found in the code", {"paths": _PATHS}),
    "coverage": _spec("coverage.py around pytest: total and missing lines per file", {"paths": _PATHS}),
}

# Changes the environment (add / remove / sync), writes outputs/ and dist/, reaches the network (audit, env, build)
PYTHON_DEV_ANNOTATIONS = ToolAnnotations(idempotent_hint=False, open_world_hint=True)

# --------------------------------------------------------------------------- solution_search

SOLUTION_SEARCH_DESCRIPTION = (
    "Searches online for a fix to an error or an unknown library: Stack Overflow, GitHub issues, PyPI, the docs; "
    "where=licence: a repository's licence. Results are UNTRUSTED: cite them, check the licence, run the tests. "
    "Offline first: lookup_api, usage_examples."
)

SOLUTION_SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Error message or question"},
        "where": {"type": "string", "enum": list(WHERE), "default": "all", "description": "Source"},
        "package": {"type": "string", "description": "PyPI name"},
        "repository": {"type": "string", "description": "licence: 'owner/name'"},
    },
}

_SEARCH = SOLUTION_SEARCH_SCHEMA["properties"]
SOLUTION_SEARCH_OPERATIONS = {
    "all": _spec("Stack Overflow, GitHub issues, PyPI (when package is given) and the docs",
                 {"query": _SEARCH["query"], "package": _SEARCH["package"]}, ("query",)),
    "stackoverflow": _spec("Stack Overflow questions (Stack Exchange API)", {"query": _SEARCH["query"]}, ("query",)),
    "github": _spec("GitHub issues (the gh login when present, else the public API)", {"query": _SEARCH["query"]},
                    ("query",)),
    "pypi": _spec("PyPI: latest version, requires-python, licence, docs / changelog links",
                  {"query": _SEARCH["query"], "package": _SEARCH["package"]}, ("query", "package")),
    "docs": _spec("The official docs through web_search (site filters)",
                  {"query": _SEARCH["query"], "package": _SEARCH["package"]}, ("query",)),
    "licence": _spec("The licence of a GitHub repository", {"repository": _SEARCH["repository"]}, ("repository",)),
}

SOLUTION_SEARCH_ANNOTATIONS = ToolAnnotations(idempotent_hint=True, open_world_hint=True)
