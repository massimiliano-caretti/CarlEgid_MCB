"""
A module that moved keeps its old name as the very same module object (patching either name patches both):

    from engine.llm.catalogue import model_profile as _moved
    moved_module.stands_for(__name__, _moved)

Replacing sys.modules[name] alone is not enough. A thread that imports the old name while another one is still loading
it already holds the old, empty module and, when the load ends, reads its names there: "cannot import name ...". At a
start the warm-up and the first message import at the same time, and on a slow computer that message ended in an
internal error. So the old module gets the names too, before the replacement.
"""

from __future__ import annotations

import sys
from types import ModuleType


def stands_for(name: str, module: ModuleType) -> None:
    """The old module `name`, still loading, becomes `module`; whoever already holds the old object finds the names."""
    old = sys.modules.get(name)
    if old is not None and old is not module:
        vars(old).update({key: value for key, value in vars(module).items() if not key.startswith("__")})
    sys.modules[name] = module
