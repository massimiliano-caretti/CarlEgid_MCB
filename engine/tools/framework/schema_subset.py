"""The per-provider JSON Schema subset of the tool schemas moved to engine/llm/backends/schema_subset.py (C4: the
model backends use it); this address is the same module."""

import sys

from engine.llm.backends import schema_subset as _moved

sys.modules[__name__] = _moved
