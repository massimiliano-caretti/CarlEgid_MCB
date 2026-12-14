"""
The registry of AppliCE kinds (engine/assistant/artifacts/kinds/__init__.py) loads a kind's module on first use, not
at start-up (2026-12-14: 50 fewer modules at start). Every name must lead to its own module's KIND, and the names alone
must not load any kind.
"""

from __future__ import annotations

import ast
import subprocess
import sys

from engine.assistant.artifacts.kinds import KINDS, MODULES, kind


def test_every_name_leads_to_its_own_kind():
    assert list(KINDS) == list(MODULES) and len(KINDS) == len(MODULES)
    for name in MODULES:
        assert KINDS[name].name == name and kind(name) is KINDS[name]
    assert "page" not in KINDS and kind("page") is None and KINDS.get("nope") is None


def test_the_names_load_no_kind():
    code = ("import sys\nfrom engine.assistant.artifacts.kinds import KINDS\nnames = list(KINDS) + ['react' in KINDS]\n"
            "print(sorted(m for m in sys.modules if m.startswith('engine.assistant.artifacts.kinds.')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    loaded = ast.literal_eval(out)                                   # a printed list of module names
    assert not [m for m in loaded if m.rsplit(".", 1)[1] in set(MODULES.values())], loaded
