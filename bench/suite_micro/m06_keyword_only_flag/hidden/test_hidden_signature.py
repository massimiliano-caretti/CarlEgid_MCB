import inspect
from pathlib import Path

import notify.jobs
from notify.send import send


def test_keyword_only_with_default():
    parameter = inspect.signature(send).parameters["urgent"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is False
    assert send("x", "y") == "x: y"


def test_callers_pass_it_by_name():
    source = Path(notify.jobs.__file__).read_text(encoding="utf-8")
    assert source.count("urgent=") == 2
