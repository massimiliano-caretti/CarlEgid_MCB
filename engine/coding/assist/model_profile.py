"""Moved to engine.llm.catalogue.model_profile (G:001.0073, C4): this name is the same module object."""

import sys

from engine.llm.catalogue import model_profile as _moved

sys.modules[__name__] = _moved
