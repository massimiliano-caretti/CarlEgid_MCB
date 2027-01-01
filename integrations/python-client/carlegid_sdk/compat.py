"""
API version check (versioning: integrations/python-client/README.md "Versioning"): at the first call of a session the
engine's version (GET /api/version, "G:<major>.<build>") is compared with the major this SDK was written for; a
different major, or an engine too old to say its version, gives a CarlEgidCompatibilityWarning (never a silent
failure, never a stop: the call goes on). An engine that cannot be reached raises as any other call.

Renamed options: a changed name keeps its old form for at least one minor version (section 8). `renamed()`
declares one (old name, new name, the version that renamed it, the version that drops it) and
`accept_renamed(cls, table)` makes a (not frozen) dataclass accept the old keyword in its constructor and as an
attribute (read or set), with a DeprecationWarning naming the new form; giving both forms at once is a TypeError.
"""

from __future__ import annotations

import functools
import re
import warnings
from dataclasses import dataclass
from typing import Any

__all__ = ["CarlEgidCompatibilityWarning", "Renamed", "accept_renamed", "check", "renamed"]    # the public API
ENGINE_MAJOR = "001"
VERSION = re.compile(r"^G:(\d{3})\.(\d{4})$")


class CarlEgidCompatibilityWarning(UserWarning):
    pass


def check(transport: Any) -> str | None:
    """The engine's version (None when it gives none); warns once per transport on a mismatch."""
    if getattr(transport, "_carlegid_sdk_checked", False):
        return getattr(transport, "_carlegid_sdk_version", None)
    from carlegid_client import CarlEgidError
    try:
        answer = transport.request("GET", "/api/version") or {}
    except CarlEgidError as exc:
        if exc.status == 0:
            raise
        answer = {}
    version = str(answer.get("version") or "") if isinstance(answer, dict) else ""
    found = VERSION.match(version)
    if not found:
        warnings.warn("The CarlEgid engine does not say its API version: it may be older than this SDK",
                      CarlEgidCompatibilityWarning, stacklevel=3)
    elif found.group(1) != ENGINE_MAJOR:
        warnings.warn(f"The CarlEgid engine is {version}; this SDK was written for G:{ENGINE_MAJOR}.x",
                      CarlEgidCompatibilityWarning, stacklevel=3)
    try:
        transport._carlegid_sdk_checked, transport._carlegid_sdk_version = True, version or None
    except AttributeError:                                 # a transport with __slots__: checked again next time
        pass
    return version or None


# --------------------------------------------------------------------------- #
# Renamed options: the old form accepted for a while, with a DeprecationWarning
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Renamed:
    old: str
    new: str
    since: str                     # the SDK version that renamed it
    removed_in: str                # the first version without the old form

    def message(self, owner: str) -> str:
        return (f"{owner}: '{self.old}' is deprecated since carlegid-sdk {self.since} and goes away in "
                f"{self.removed_in}: use '{self.new}'")


def renamed(old: str, new: str, since: str, removed_in: str) -> Renamed:
    return Renamed(old, new, since, removed_in)


def deprecated(entry: Renamed, owner: str, stacklevel: int = 3) -> None:
    warnings.warn(entry.message(owner), DeprecationWarning, stacklevel=stacklevel)


def translate(kwargs: dict[str, Any], table: dict[str, Renamed], owner: str, stacklevel: int = 4) -> dict[str, Any]:
    """The keywords with every old name replaced by its new one (a warning for each); both forms: TypeError."""
    if not table or not kwargs.keys() & table.keys():
        return kwargs
    changed = dict(kwargs)
    for old, entry in table.items():
        if old not in changed:
            continue
        if entry.new in changed:
            raise TypeError(f"{owner}: give '{entry.new}' or the deprecated '{old}', not both")
        deprecated(entry, owner, stacklevel)
        changed[entry.new] = changed.pop(old)
    return changed


def accept_renamed(cls: type, table: dict[str, Renamed]) -> type:
    """The class's constructor and attributes also take the old names of `table` (see the module's docstring)."""
    original = cls.__init__

    @functools.wraps(original)
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **translate(kwargs, table, cls.__name__))

    def __getattr__(self, name: str) -> Any:            # only reached for names the instance does not have
        entry = table.get(name)
        if entry is None:
            raise AttributeError(f"{cls.__name__!r} object has no attribute {name!r}")
        deprecated(entry, cls.__name__)
        return getattr(self, entry.new)

    def __setattr__(self, name: str, value: Any) -> None:
        entry = table.get(name)
        if entry is not None:
            deprecated(entry, cls.__name__)
            name = entry.new
        object.__setattr__(self, name, value)

    cls.__init__, cls.__getattr__, cls.__setattr__ = __init__, __getattr__, __setattr__
    cls.RENAMED = dict(table)
    return cls
