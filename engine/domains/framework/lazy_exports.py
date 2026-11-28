"""
Lazy re-exports of a domain agent's tools package (PEP 562, I217 M2 g): every name the package exported stays
importable from it, but each is imported from its own module only when it is first read, so loading one tool class
(a manifest's main tool, `module:Class`) loads that tool's module and what it needs, not every tool of the agent.

    __getattr__, __dir__ = lazy_exports(__name__, {
        "engine.domains.arts.music.tools.theory": ("MusicTheoryTool",),
        "engine.domains.computing.julia": ("tool_schemas as defs",),   # `from X import a as b`
    }, modules=("json", "numpy as np"))                                # `import X (as Y)`

A name is read from its module at every access (never copied into the package), so a test that patches the module
that defines a name is seen through the package too, as the `_PATCHED` names of the split modules always were; a
patch of the package itself (monkeypatch / mock.patch on `<package>.name`) works as before. A submodule of the
package (`tools.common`) is imported when read, as the eager package had them all imported.
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any, Callable


def lazy_exports(package: str, exports: dict[str, tuple[str, ...]], modules: tuple[str, ...] = ()
                 ) -> tuple[Callable[[str], Any], Callable[[], list[str]]]:
    """
    The module-level `__getattr__` and `__dir__` of `package` for `exports` ({module: ("name" | "attr as name")},
    `from module import ...`) and `modules` (("json", "numpy as np"), `import module`).
    """
    where: dict[str, tuple[str, str]] = {}
    for module, names in exports.items():
        for entry in names:
            attribute, _, alias = entry.partition(" as ")
            where[alias or attribute] = (module, attribute)
    for entry in modules:
        module, _, alias = entry.partition(" as ")
        where[alias or module] = (module, "")
    submodules: list[frozenset[str]] = []

    def _submodules() -> frozenset[str]:
        if not submodules:
            path = getattr(importlib.import_module(package), "__path__", ())
            submodules.append(frozenset(info.name for info in pkgutil.iter_modules(path)))
        return submodules[0]

    def __getattr__(name: str) -> Any:
        found = where.get(name)
        if found is not None:
            module, attribute = found
            source = importlib.import_module(module)
            if not attribute:                            # `import module`
                return source
            try:
                return getattr(source, attribute)
            except AttributeError:                       # `from package import submodule`, not imported yet
                return importlib.import_module(f"{module}.{attribute}")
        if not name.startswith("__") and name in _submodules():
            return importlib.import_module(f"{package}.{name}")
        raise AttributeError(f"module {package!r} has no attribute {name!r}")

    def __dir__() -> list[str]:
        return sorted(set(vars(importlib.import_module(package))) | set(where) | _submodules())

    return __getattr__, __dir__
