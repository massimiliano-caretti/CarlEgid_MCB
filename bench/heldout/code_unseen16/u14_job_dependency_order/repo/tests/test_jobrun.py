import pytest

from jobrun.config import ConfigError, parse
from jobrun.planner import plan
from jobrun.runner import run


def jobs():
    return parse({"jobs": {"lint": {"cmd": "true"}, "unit": {"cmd": "true"}, "docs": {"cmd": "true"}}})


def test_plan_without_needs_is_file_order():
    assert plan(jobs()) == ["lint", "unit", "docs"]


def test_unknown_need():
    with pytest.raises(ConfigError):
        parse({"jobs": {"a": {"cmd": "x", "needs": ["b"]}}})


def test_run_all_ok():
    assert run(jobs(), ["lint", "unit"], lambda job: 0) == {"lint": "ok", "unit": "ok"}
