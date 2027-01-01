"""
Whether another Python (the voice or media environment) has the modules a worker needs, without importing them.

  missing_modules(python, *modules) -> the ones it does not have, () when all are there

Importing them for the answer loaded torch: 0.2 s from a warm disk, 12-70 s on a busy computer, while the page's first
request waited; and past its time limit an installed voice was taken for a missing one until the next start. Looking
the modules up takes 0.06 s on the same busy computer (measured 2026-12-27). An installation that is there but broken
is reported by the worker itself when it starts, with the real reason.

Raises OSError when the interpreter cannot run and subprocess.TimeoutExpired when it does not answer: "not known now",
which a caller must not remember as "not installed".
"""

from __future__ import annotations

import subprocess

LOOKUP_TIMEOUT_S = 30.0
_LOOKUP = "import sys\nfrom importlib.util import find_spec\nprint(*[m for m in sys.argv[1:] if find_spec(m) is None])"


def missing_modules(python: str | object, *modules: str, timeout_s: float = LOOKUP_TIMEOUT_S) -> tuple[str, ...]:
    """The top-level `modules` the interpreter does not have (blocking: call it in a thread)."""
    done = subprocess.run([str(python), "-c", _LOOKUP, *modules], capture_output=True, text=True, timeout=timeout_s,
                          check=False)
    if done.returncode != 0:
        raise OSError(f"{python} ended with code {done.returncode}: {done.stderr.strip()[-200:]}")
    return tuple(done.stdout.split())


__all__ = ["LOOKUP_TIMEOUT_S", "missing_modules"]
