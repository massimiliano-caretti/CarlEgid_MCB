"""agent.probe_cap_new_target: past the cap a script still runs when it checks a project name no script checked yet."""

from types import SimpleNamespace

from engine.coding.strategies.probe_scripts import ProbeCounter, counter_for, project_names

PRINTS = "\nprint(1)\nprint(2)\nprint(3)\n"
SERVICE = {"code": "from shop import Service" + PRINTS}
MAKE_ID = {"code": "from shop.models import make_id" + PRINTS}


def spent(new_target: bool) -> ProbeCounter:
    counter = ProbeCounter(cap=3, strict=True, new_target=new_target)
    for _ in range(3):
        counter.observe("run_python", SERVICE, changed=False)
    return counter


def test_project_names_leave_the_standard_library_out():
    assert project_names("import json\nfrom collections import deque\njson.dumps(1)") == frozenset()
    assert project_names("import shop.models as m\nfrom shop import cart\nm.make_id()\ncart.total()") == {
        "cart", "make_id", "total"}
    assert project_names("def broken(") == frozenset()


def test_a_new_target_runs_and_a_repeated_one_is_refused():
    counter = spent(True)
    assert counter.refusal("run_python", MAKE_ID) == ""
    counter.observe("run_python", MAKE_ID, changed=False)
    assert counter.refusal("run_python", MAKE_ID).startswith("NOT RUN")
    assert counter.refusal("run_python", SERVICE).startswith("NOT RUN")
    assert counter.refusal("run_shell", {"command": "python -c 'print(1)'"}).startswith("NOT RUN")


def test_new_targets_end_at_twice_the_cap():
    counter = spent(True)
    counter.run = 6
    assert counter.refusal("run_python", MAKE_ID).startswith("NOT RUN")


def test_off_is_the_cap_as_before():
    assert spent(False).refusal("run_python", MAKE_ID).startswith("NOT RUN")
    agent = SimpleNamespace(probe_nudge="on", probe_cap=3, probe_cap_strict=True)
    assert counter_for(SimpleNamespace(agent=agent)).new_target is False


def test_the_note_at_the_cap_does_not_say_that_every_script_is_closed():
    counter = ProbeCounter(cap=1, strict=True, new_target=True)
    assert "no script has checked yet" in counter.observe("run_python", SERVICE, changed=False)
    counter = ProbeCounter(cap=1, strict=True)
    assert "scripts are closed" in counter.observe("run_python", SERVICE, changed=False)
