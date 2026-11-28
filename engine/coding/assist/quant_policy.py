"""Moved to engine.llm.catalogue.quant_policy (G:001.0073, C4): this name is the same module object."""

import sys

from engine.llm.catalogue import quant_policy as _moved

sys.modules[__name__] = _moved
