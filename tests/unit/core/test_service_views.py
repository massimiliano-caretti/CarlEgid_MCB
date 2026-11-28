"""
The narrow service views (AR-11, engine/core/service_views.py): EngineServices satisfies every view structurally,
each member carries exactly the container's type, every type of the container resolves (no `Any` left), and the
count of `context.services.` uses and the modules receiving the whole container (per subsystem) only shrink.
"""

from __future__ import annotations

import ast
import inspect
import typing
from pathlib import Path

from engine.app import container
from engine.app.container import EngineServices
from engine.core import service_views
from engine.core.service_views import VIEWS

ROOT = Path(__file__).resolve().parents[3]
CONTEXT_SERVICES_USES = 0


def _namespace(module) -> dict:
    """The module's globals plus the names it imports under `if TYPE_CHECKING:` (to resolve its annotations)."""
    namespace = dict(vars(module))
    for node in ast.parse(inspect.getsource(module)).body:
        if isinstance(node, ast.If) and getattr(node.test, "id", "") == "TYPE_CHECKING":
            exec(compile(ast.Module(body=node.body, type_ignores=[]), module.__file__, "exec"), namespace)
    return namespace


def _members(view) -> dict[str, str]:
    members = {}
    for klass in reversed(view.__mro__):
        if klass in VIEWS:
            members.update(klass.__dict__.get("__annotations__", {}))
    return members


def test_every_member_has_the_containers_annotation():
    fields = EngineServices.__annotations__
    for view in VIEWS:
        members = _members(view)
        assert members, view
        for name, annotation in members.items():
            assert name in fields, f"{view.__name__}.{name}: not a field of EngineServices"
            assert annotation == fields[name], f"{view.__name__}.{name}: {annotation} != {fields[name]}"


def test_every_type_resolves_and_none_is_any():
    hints = typing.get_type_hints(EngineServices, globalns=_namespace(container))
    assert len(hints) >= 70
    assert [name for name, hint in hints.items() if hint is typing.Any] == []
    for view in VIEWS:
        typing.get_type_hints(view, globalns=_namespace(service_views))


def test_the_built_container_is_every_view(services):
    for view in VIEWS:
        assert isinstance(services, view), view.__name__


def test_context_services_uses_only_shrink():
    uses = sum(path.read_text(encoding="utf-8").count("context.services.")
               for path in (ROOT / "engine").rglob("*.py"))
    assert uses <= CONTEXT_SERVICES_USES, \
        f"{uses} `context.services.` uses (> {CONTEXT_SERVICES_USES}): pass the narrowest view instead"
    assert uses == CONTEXT_SERVICES_USES, f"{uses} uses now: lower CONTEXT_SERVICES_USES to {uses}"


def test_modules_receiving_the_whole_container_only_fall():
    """C3: per subsystem, the modules taking the whole EngineServices (tests/support/whole_container.py)."""
    from tests.support import whole_container

    grown, fallen = whole_container.compare(whole_container.counts(), whole_container.baseline())
    assert not grown, f"more modules take the whole container (pass a view of engine/core/service_views.py): {grown}"
    assert not fallen, f"fewer now: run `python -m tests.support.whole_container --record` ({fallen})"


def test_functions_receiving_the_whole_container_only_fall():
    """C3: the same per function, so a module that keeps one (a ToolContext holder) narrows all the others."""
    from tests.support import whole_container

    now, before = whole_container.counts(functions=True), whole_container.baseline(functions=True)
    grown, fallen = whole_container.compare(now, before)
    assert not grown, f"more functions take the whole container (pass a view of engine/core/service_views.py): {grown}"
    assert not fallen, f"fewer now: run `python -m tests.support.whole_container --record` ({fallen})"
