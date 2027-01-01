"""
YAML of CarlEgid's own configuration files read with libyaml's C parser when PyYAML was built with it, else the
pure-Python SafeLoader: the same values (tests/unit/core/test_yaml_fast.py compares both on every such file of the
repository), ~18x faster on config/settings.yaml (162 ms -> 9 ms, measured; I217 M1 h). Error messages may word
the position differently, so user-supplied YAML whose errors are shown keeps yaml.safe_load.
"""

from __future__ import annotations

from typing import Any

import yaml

SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(text: str | bytes) -> Any:
    return yaml.load(text, Loader=SAFE_LOADER)
