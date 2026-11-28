"""Moved to engine.llm.catalogue.route_outcomes (G:001.0075, C4): this name is the same module object."""

import sys

from engine.llm.catalogue import route_outcomes as _moved

sys.modules[__name__] = _moved
