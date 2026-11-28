"""A red run whose failing tests changed is progress, read from the structured test record, not from the text."""

from types import SimpleNamespace

from engine.agents.loop.progress import ProgressMixin as Mixin


class _Loop(Mixin):
    pass


def _red(*names):
    return SimpleNamespace(test_record=SimpleNamespace(failing=lambda: list(names)))


def test_only_a_changed_red_set_counts():
    loop = _Loop()
    assert not loop._failing_tests_moved(_red("t::a", "t::b"))
    assert loop._failing_tests_moved(_red("t::b"))
    assert not loop._failing_tests_moved(_red("t::b"))


def test_a_result_without_a_record_changes_nothing():
    """A repeat from the rerun cache has no record: it neither moves the set nor forgets it."""
    loop = _Loop()
    loop._failing_tests_moved(_red("t::a"))
    assert not loop._failing_tests_moved(SimpleNamespace(test_record=None))
    assert loop._failing_tests_moved(_red("t::b"))
