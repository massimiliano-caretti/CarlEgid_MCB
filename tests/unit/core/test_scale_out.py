"""
engine/core/scale_out.py: today's in-memory classes still provide the seams a shared backend would implement (every
method, async where the protocol is async, the same parameter names and defaults).
"""

from __future__ import annotations

import importlib
import inspect

import pytest

from engine.core import scale_out


def _implementation(path: str) -> type:
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def _is_async(function) -> bool:
    return inspect.iscoroutinefunction(function) or inspect.isasyncgenfunction(function)


def _returns_async_iterator(function) -> bool:
    return "AsyncIterator" in str(inspect.signature(function).return_annotation)


@pytest.mark.parametrize("seam", sorted(scale_out.SEAMS))
def test_todays_class_provides_the_seam(seam):
    protocol, path = scale_out.SEAMS[seam]
    implementation = _implementation(path)
    methods = [name for name, value in vars(protocol).items() if inspect.isfunction(value) and not name.startswith("_")]
    assert methods, seam
    for name in methods:
        wanted, found = getattr(protocol, name), getattr(implementation, name, None)
        assert callable(found), f"{path} has no {name}"
        if _returns_async_iterator(wanted):
            assert inspect.isasyncgenfunction(found) or _returns_async_iterator(found), f"{path}.{name}: not a stream"
        else:
            assert _is_async(wanted) == _is_async(found), f"{path}.{name}: async differs"
        given = inspect.signature(found).parameters
        for parameter in list(inspect.signature(wanted).parameters.values())[1:]:
            if parameter.kind is parameter.VAR_KEYWORD:
                continue
            assert parameter.name in given, f"{path}.{name}: no parameter {parameter.name}"
            if parameter.default is not parameter.empty:
                assert given[parameter.name].default == parameter.default, f"{path}.{name}({parameter.name})"


def test_the_seams_name_every_role_once():
    assert sorted(scale_out.SEAMS) == ["JobScheduler", "ModelAdmission", "PermissionBroker", "TurnEvents",
                                       "TurnRegistry"]
    assert len({path for _, path in scale_out.SEAMS.values()}) == len(scale_out.SEAMS)
