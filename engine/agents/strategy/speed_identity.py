"""Moved to engine.llm.speeds.identity (G:001.0070): this name is the same module object."""

import sys

from engine.llm.speeds import identity as _moved

sys.modules[__name__] = _moved
