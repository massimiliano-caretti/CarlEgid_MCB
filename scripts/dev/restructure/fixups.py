"""
The edits the generic rewrite cannot infer, scripted so the real run stays mechanical (restructure.py fixups).

Each fixup names its file by the OLD path (found through the lock), the exact text it expects after the rewrite
and its replacement. A fixup whose text is not found fails loudly: main changed that code since the rehearsal, so
the runbook says to look at it by hand (the expected text is printed). A fixup already applied is skipped, so the
command can run twice.
"""

from __future__ import annotations

import re
from pathlib import Path

REGISTRY = "engine/agents/domain/registry.py"
ROUTE_INVENTORY = "tests/test_network_route_inventory.py"

# (old path, exact text after the rewrite, replacement)
REPLACEMENTS: list[tuple[str, str, str]] = [
    # The built-in agents load in the order of their NAMES (the old module order), whatever their family folders:
    # the offer order, the delegate_task enum and the reference texts stay byte-identical.
    (REGISTRY,
     """        for module_name in BUILTIN_MODULES:
            try:
                agent = getattr(importlib.import_module(module_name), "AGENT")
                problems = validate(agent)
                if problems:
                    logger.warning("Domain agent %s not loaded: %s", module_name, "; ".join(problems))
                    continue
                _agents.setdefault(agent.name, agent)
            except Exception as exc:                 # one broken agent never breaks the others
                logger.warning("Domain agent %s not loaded: %s", module_name, exc)
        _loaded = True""",
     """        loaded = []
        for module_name in BUILTIN_MODULES:
            try:
                agent = getattr(importlib.import_module(module_name), "AGENT")
                problems = validate(agent)
                if problems:
                    logger.warning("Domain agent %s not loaded: %s", module_name, "; ".join(problems))
                    continue
                loaded.append(agent)
            except Exception as exc:                 # one broken agent never breaks the others
                logger.warning("Domain agent %s not loaded: %s", module_name, exc)
        for agent in sorted(loaded, key=lambda item: item.name):    # in the order of the names, not of the folders
            _agents.setdefault(agent.name, agent)
        _loaded = True"""),
    (REGISTRY,
     """# Built-in domain agents: one module per agent, e.g. "engine.domains.everyday.cameras.agent" (append, keep sorted)""",
     """# Built-in domain agents: the agent.py of each folder engine/domains/<family>/<name>/ (append, keep sorted)"""),
    # the domain-agent guide describes the new folder of an agent
    ("scripts/dev/DOMAIN_AGENT_GUIDE.md",
     """```
engine/domains/<name>.py          the declaration: AGENT = DomainAgent(...) (+ its agent-only tools)
engine/domains/<name>_playbook.md the method guide (read only when the agent runs)
engine/<field>/...                             the real logic (readers, clients, computations), unit-testable alone
tests/test_<group>_<item>_*.py                 the tests (section 9)
```

Add `"engine.domains.<name>"` to `registry.BUILTIN_MODULES` (one line, keep the tuple sorted: several""",
     """```
engine/domains/<family>/<name>/__init__.py   the package docstring: a map of the folder
engine/domains/<family>/<name>/agent.py      the declaration: AGENT = DomainAgent(...) (+ its agent-only tools)
engine/domains/<family>/<name>/playbook.md   the method guide (read only when the agent runs)
engine/domains/<family>/<name>/tools.py      its tools (a tools/ package with one module per tool when it grows)
engine/domains/<family>/<name>/*.py          the real logic (readers, clients, computations), unit-testable alone
tests/unit/domains/<family>/<name>/test_*.py the tests (section 9)
```

Families: science, engineering, computing, humanities, arts, everyday, professional (one folder per agent, nothing
else in a family folder; tests/test_structure.py checks it). Shared file formats go to engine/formats/, not into an
agent's folder.

Add `"engine.domains.<family>.<name>.agent"` to `registry.BUILTIN_MODULES` (one line, keep the tuple sorted: several"""),
    ("scripts/dev/DOMAIN_AGENT_GUIDE.md", "four `tests/test_framework_*.py` files). Copy its shape.",
     "`tests/unit/domains/framework/test_framework_*.py` files). Copy its shape."),
    ("scripts/dev/DOMAIN_AGENT_GUIDE.md", "Run your tests plus `tests/test_framework_*.py` and",
     "Run your tests plus `tests/unit/domains/framework/test_framework_*.py` and"),
    ("scripts/dev/IMPLEMENT_GUIDE.md", "New test files: tests/test_<group>_<item>_*.py.",
     "New test files: tests/unit/<engine path of the code>/test_<subject>.py (the item code goes in the docstring,\n"
     "   never in the file name; tests/test_structure.py checks the layout)."),
    # the document loaders import their siblings by a composed name (f"engine.knowledge.{module}")
    ("engine/knowledge/document_loaders.py",
     '''def _lazy(module: str, name: str) -> Callable[[Path], LoadedDocument]:''',
     '''# the loader modules of engine/knowledge/loaders/ by the short names the extractor table uses
LOADER_MODULES = {"audio_loaders": "audio", "diagram_loaders": "diagrams", "ebook_loaders": "ebooks",
                  "graphics_loaders": "graphics", "health_loaders": "health", "legislation_loaders": "legislation",
                  "markup_loaders": "markup", "musicfile_loaders": "musician_files", "office_loaders": "office"}


def _lazy(module: str, name: str) -> Callable[[Path], LoadedDocument]:'''),
    ("engine/knowledge/document_loaders.py",
     '''importlib.import_module(f"engine.knowledge.{module}")''',
     '''importlib.import_module(f"engine.knowledge.loaders.{LOADER_MODULES[module]}")'''),
    # a fake CarlEgid tree built in tmp: its i18n test stays at the root of ITS tests/
    ("tests/test_difficulty_and_ripple.py",
     '''(root / "tests" / "integration" / "test_i18n.py")''', '''(root / "tests" / "test_i18n.py")'''),
    # anchored on ANOTHER module's __file__ (the tools module, now three levels below engine/)
    ("tests/test_mathematics_i147_agent.py",
     '''pylib = str(Path(mt.__file__).resolve().parents[1] / "agent_helpers" / "pylib")''',
     '''pylib = str(Path(mt.__file__).resolve().parents[3] / "sandbox" / "helpers" / "pylib")'''),
    # basenames checked by tests (the files were renamed)
    ("tests/test_statfiles_engine.py",
     '''"agent_helpers/pylib/carlegid_data.py" in result.output''',
     '''"sandbox/helpers/pylib/carlegid_data.py" in result.output'''),
    ("tests/test_sandbox_i123_limited_network.py",
     '''not any("net_relay" in part for part in plan.prefix)''',
     '''not any("network/relay.py" in part for part in plan.prefix)'''),
    ("tests/test_sandbox_i123_limited_network.py",
     '''any(part.endswith("net_relay.py") for part in tests_plan.prefix)''',
     '''any(part.endswith("network/relay.py") for part in tests_plan.prefix)'''),
    ("tests/test_sandbox_i123_limited_network.py",
     '''not any("net_relay" in p for p in explicit_off.prefix)''',
     '''not any("network/relay.py" in p for p in explicit_off.prefix)'''),
    # a test that builds a fake project tree: the prompts module is one level deeper now
    ("tests/test_reliability_fixes.py",
     """    (tmp_path / "engine" / "agents").mkdir(parents=True)""",
     """    (tmp_path / "engine" / "agents" / "prompts").mkdir(parents=True)"""),
]


# definitions the fixups change on purpose (verify.py defs reports them as expected)
TOUCHED = [(REGISTRY, "_load_builtin"), (ROUTE_INVENTORY, "route_modules"),
           (ROUTE_INVENTORY, "test_every_route_module_is_mounted_by_the_app"),
           ("tests/test_reliability_fixes.py", "test_harness_version_changes_with_the_prompt")]


def _new(lock: dict[str, str | None], old: str) -> str:
    return lock.get(old) or old


def sort_builtin_modules(lock: dict[str, str | None]) -> int:
    """BUILTIN_MODULES stays sorted (several branches append to it): sort the rewritten module paths."""
    path = Path(_new(lock, REGISTRY))
    text = path.read_text(encoding="utf-8")
    match = re.search(r"(BUILTIN_MODULES: tuple\[str, \.\.\.\] = \(\n)((?:    \"[\w.]+\",\n)+)(\))", text)
    if not match:
        print(f"FIXUP NOT APPLIED {path}: BUILTIN_MODULES block not found")
        return 1
    lines = sorted(match.group(2).splitlines(keepends=True))
    path.write_text(text[:match.start(2)] + "".join(lines) + text[match.end(2):], encoding="utf-8")
    return 0


def route_inventory(lock: dict[str, str | None]) -> int:
    """The network route inventory listed engine/api/routes_*.py by stem; the routes are now packages by area.
    Its reviewed table is keyed by the module path under engine/api (e.g. "routes.files.files")."""
    path = Path(_new(lock, ROUTE_INVENTORY))
    text = path.read_text(encoding="utf-8")
    old_function = '''def route_modules() -> list[str]:
    return sorted(path.stem for path in API_DIR.glob("routes_*.py"))'''
    new_function = '''def route_modules() -> list[str]:
    """Every module under engine/api/ that may hold a router, as its dotted path below engine.api."""
    return sorted(".".join(path.relative_to(API_DIR).with_suffix("").parts) for path in API_DIR.rglob("*.py")
                  if path.name != "__init__.py" and path.parent != API_DIR)'''
    old_main = '''    main = (API_DIR.parent / "main.py").read_text(encoding="utf-8")'''
    new_main = '''    main = (API_DIR.parent / "app" / "main.py").read_text(encoding="utf-8")'''
    old_check = '''    assert [name for name in with_router if not re.search(rf"\\b{name}\\b", main)] == []'''
    new_check = '''    mounted = [name for name in with_router
               if re.search(rf"from engine\\.api\\.{re.escape(name.rpartition('.')[0])} import (?:\\([^)]*|[^\\n]*)\\b"
                            rf"{name.rpartition('.')[2]}\\b", main)]
    assert sorted(set(with_router) - set(mounted)) == []'''
    failures = 0
    for before, after in ((old_function, new_function), (old_main, new_main), (old_check, new_check)):
        if before in text:
            text = text.replace(before, after, 1)
        elif after not in text:
            print(f"FIXUP NOT APPLIED {path}: expected text not found:\n{before}\n")
            failures += 1
    # reviewed table: "routes_files" -> "routes.files.files"
    stems = {}
    for old, new in lock.items():
        if old.startswith("engine/api/") and old.count("/") == 2 and new and new.startswith("engine/api/"):
            stems[Path(old).stem] = ".".join(Path(new[len("engine/api/"):]).with_suffix("").parts)
    text = re.sub(r'^(    )"(\w+)": \{', lambda m: f'{m.group(1)}"{stems.get(m.group(2), m.group(2))}": {{', text,
                  flags=re.M)
    path.write_text(text, encoding="utf-8")
    return failures


# functions(lock) -> number of failures, for edits that need code
FUNCTIONS = [sort_builtin_modules, route_inventory]


def apply(lock: dict[str, str | None]) -> int:
    failures = 0
    for old_path, before, after in REPLACEMENTS:
        path = Path(_new(lock, old_path))
        if not path.is_file():
            print(f"fixup skipped: {path} no longer exists (split since: the fixup was applied before)")
            continue
        text = path.read_text(encoding="utf-8")
        if before not in text:
            if after in text:
                continue                                    # already applied
            print(f"FIXUP NOT APPLIED {path}: expected text not found:\n{before}\n")
            failures += 1
            continue
        path.write_text(text.replace(before, after, 1), encoding="utf-8")
    for function in FUNCTIONS:
        failures += function(lock)
    print(f"fixups: {len(REPLACEMENTS) + len(FUNCTIONS)} defined, {failures} failed")
    return 1 if failures else 0
