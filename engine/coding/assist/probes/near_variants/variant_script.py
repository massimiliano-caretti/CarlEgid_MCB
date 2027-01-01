"""
Runs probe_script.py (copied beside this file into the job folder) with one more kind of value: an object of the
standard library built by its constructor, {"k": "new", "module": "datetime", "name": "date", "args": [2024, 1, 31]}.
The near variants take their inputs from tests, where dates and decimals are common; everything else (imports, limits,
old and new version, results) is the probe script's.

    python variant_script.py <config.json>
"""

import importlib
import importlib.util
import os
import sys

ALLOWED = {"datetime": ("date", "datetime", "time", "timedelta"), "decimal": ("Decimal",), "fractions": ("Fraction",)}


def load():
    """probe_script under a private name (a project may have a module with that name)."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "probe_script.py")
    spec = importlib.util.spec_from_file_location("__carlegid_probe_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plain = module.build

    def build(value, n=None):
        if value["k"] != "new":
            return plain(value, n)
        if value["name"] not in ALLOWED.get(value["module"], ()):
            raise ValueError("not a value of the standard library: %s" % value["name"])
        return getattr(importlib.import_module(value["module"]), value["name"])(*value["args"])

    module.build = build                                  # the script's own nested values go through it too
    return module


if __name__ == "__main__":
    sys.exit(load().main(sys.argv))
