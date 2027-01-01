"""The per-provider JSON Schema subset of the tool schemas moved to engine/llm/backends/schema_subset.py (C4: the
model backends use it); this address is the same module."""

from engine.core import moved_module
from engine.llm.backends import schema_subset as _moved

moved_module.stands_for(__name__, _moved)
