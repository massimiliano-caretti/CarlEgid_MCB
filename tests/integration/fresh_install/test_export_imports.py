"""
The export tree imports only what it carries: every import of an exported Python file (an import statement at any
depth, importlib.import_module / __import__ of a constant, a "package.module:attribute" registry string) that names
a module of this repository names one that scripts/dev/sync_export.py exported() also exports. A miss is an engine
that starts here and fails (or silently loses a feature, when the import is guarded) in the published tree.
"""

from __future__ import annotations

import ast
import subprocess
import textwrap
from pathlib import Path

from tests.integration.fresh_install import export_tree

ROOT = Path(__file__).resolve().parents[3]


def test_the_exported_code_imports_only_exported_modules():
    missing = export_tree.missing_imports(ROOT)
    assert not missing, "exported code imports modules the export does not carry:\n" + "\n".join(map(str, missing))


def test_the_export_carries_the_engine_and_its_settings():
    files = set(export_tree.exported_files(ROOT))
    assert {"engine/app/main.py", "config/settings.yaml", "engine/__init__.py"} <= files
    assert not any(path.startswith(("tests/", "eval/", "data/")) or path.endswith("settings.local.yaml")
                   for path in files)


def _repository(folder: Path, files: dict[str, str]) -> Path:
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(textwrap.dedent(text), encoding="utf-8")
    (folder / "scripts/dev").mkdir(parents=True)
    (folder / "scripts/dev/sync_export.py").write_text((ROOT / "scripts/dev/sync_export.py").read_text(encoding="utf-8"),
                                                        encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
    return folder


def test_a_missing_module_is_found_in_every_import_form(tmp_path):
    root = _repository(tmp_path, {
        "engine/__init__.py": "",
        "engine/maintenance/__init__.py": "",
        "engine/maintenance/evaluation/__init__.py": "",
        "engine/maintenance/evaluation/ledger.py": "",
        "engine/kept.py": "",
        "engine/plain.py": "from engine.maintenance.evaluation import ledger\nfrom engine import kept\n",
        "engine/lazy.py": """
            def later():
                try:
                    import engine.maintenance.evaluation.ledger
                except ImportError:
                    return None
            """,
        "engine/dynamic.py": "import importlib\nimportlib.import_module('engine.maintenance.evaluation.ledger')\n",
        "engine/registry.py": "TOOLS = ['engine.maintenance.evaluation.ledger:Ledger', 'engine.kept:Kept']\n",
        "engine/relative.py": "from .maintenance.evaluation import ledger\n",
    })
    found = {(item.source, item.guarded) for item in export_tree.missing_imports(root)}
    assert found == {("engine/plain.py", False), ("engine/lazy.py", True), ("engine/dynamic.py", False),
                     ("engine/registry.py", False), ("engine/relative.py", False)}


def test_a_logger_name_or_a_plain_string_is_not_an_import():
    tree = ast.parse("import logging\nlog = logging.getLogger('engine.maintenance.evaluation')\nX = 'engine: on'\n")
    assert [name for _, name, _ in export_tree._imported_names(tree, "engine/x.py")] == ["logging"]
