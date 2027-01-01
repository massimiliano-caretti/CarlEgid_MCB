"""Moved to engine.llm.speeds.identity (G:001.0070): this name is the same module object."""

from engine.core import moved_module
from engine.llm.speeds import identity as _moved

moved_module.stands_for(__name__, _moved)
