"""Moved to engine.llm.speeds.store (G:001.0070): this name is the same module object."""

import sys

from engine.llm.speeds import store as _moved

sys.modules[__name__] = _moved
