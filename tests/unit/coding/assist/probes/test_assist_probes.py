"""
Runtime probes of the changed functions (engine/coding/assist/probes, probe_function tool):

  - input generation from annotations / defaults / parameter names, edge values one parameter at a time, sized
    plans, JSON specs rebuilt by the standalone script
  - the standalone probe script run as a plain subprocess on a tmp project: a crash on [] is reported, a deliberate
    ValueError is not, a guessed wrong type is not, an infinite loop is a timeout, an O(n^2) function is flagged and
    an O(n) one is not, the old -> new differential lists a changed return value (package-relative imports too)
  - selection of the changed functions from the old / new text
  - probe_changes end to end with an injected executor, and the tool through the real sandbox
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.complexity import complexity_findings, fit_growth
from engine.coding.assist.probes.report import (BEHAVIOUR_CHANGE, COMPLEXITY, EDGE_CRASH, TIMEOUT, ProbeFinding,
                                                ProbeReport)
from engine.coding.assist.probes.runner import (PROBE_SCRIPT, ProbeOptions, analyse, build_config, changed_functions,
                                                local_executor, parse_target, probe_changes, probe_function,
                                                select_targets)

FAST = dict(budget_s=40, call_timeout_s=0.5, sizes=(128, 256, 512, 1024, 2048), repeats=3, complexity_cap_s=0.5)

CODE = textwrap.dedent('''\
    from typing import Optional


    def first(items: list[int]) -> int:
        return items[0]


    def checked(n: int) -> int:
        if n < 0:
            raise ValueError("n must not be negative")
        return n * 2


    def dedupe(items: list[int]) -> list[int]:
        seen = []
        for x in items:
            if x not in seen:
                seen.append(x)
        return seen


    def count_pairs(values: list[int]) -> int:
        count = 0
        for a in values:
            for b in values:
                if a < b:
                    count += 1
        return count


    def total(items: list[int]) -> int:
        result = 0
        for x in items:
            result += x
        return result


    def spin(n: int) -> int:
        while n != 0:
            n -= 2
        return n


    def keys_of(data):
        return sorted(data.keys())


    def mean(values: Optional[list[float]]) -> float:
        return sum(values) / len(values)
    ''')


def _script_module():
    spec = importlib.util.spec_from_file_location("probe_script_under_test", PROBE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _signature(source: str) -> inputs.Signature:
    return inputs.signature_from_ast(ast.parse(textwrap.dedent(source)).body[0])


# --------------------------------------------------------------------------- #
# Input generation
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("annotation, expected", [
    ("int", {"t": "int"}),
    ("Optional[int]", {"t": "optional", "of": {"t": "int"}}),
    ("int | None", {"t": "optional", "of": {"t": "int"}}),
    ("list[str]", {"t": "list", "of": {"t": "str"}}),
    ("typing.List[int]", {"t": "list", "of": {"t": "int"}}),
    ("dict[str, float]", {"t": "dict", "key": {"t": "str"}, "value": {"t": "float"}}),
    ("'list[int]'", {"t": "list", "of": {"t": "int"}}),
    ("Tuple[int, ...]", {"t": "tuple", "of": {"t": "int"}}),
    ("tuple[int, str]", {"t": "tuple", "items": [{"t": "int"}, {"t": "str"}]}),
    ("Sequence[float]", {"t": "list", "of": {"t": "float"}}),
    ("Literal['a', 'b']", {"t": "literal", "values": ["a", "b"]}),
    ("MyClass", None),
    ("Callable[[int], int]", None),
    ("list[MyClass]", None),
])
def test_shape_from_annotation(annotation, expected):
    assert inputs.shape_from_annotation(ast.parse(annotation, mode="eval").body) == expected


def test_signature_sources_and_skips():
    signature = _signature("def f(items, text: str, limit=10, sep=',', cache=None, *args, flag: bool = True, **kw): pass")
    by_name = {p.name: p for p in signature.params}
    assert by_name["items"].source == "name" and by_name["items"].shape == {"t": "list", "of": {"t": "int"}}
    assert by_name["text"].source == "annotation"
    assert by_name["limit"].source == "default" and by_name["limit"].shape == {"t": "int"}
    assert by_name["sep"].shape == {"t": "str"}
    assert not by_name["cache"].generated                             # None default: left to its default
    assert by_name["flag"].keyword_only and by_name["flag"].source == "annotation"
    assert signature.guessed and not signature.skip_reason
    assert "`thing`" in _signature("def f(thing): pass").skip_reason
    assert "`obj`" in _signature("def f(obj: MyClass): pass").skip_reason
    bound = inputs.signature_from_ast(ast.parse("def make(cls, n: int): pass").body[0], bound_first=True)
    assert [p.name for p in bound.params] == ["n"]


def test_edge_cases_vary_one_parameter_at_a_time_and_stay_bounded():
    signature = _signature("def f(items: list[int], scale: float, name: Optional[str] = None): pass")
    cases = inputs.edge_cases(signature, "f", max_cases=40)
    assert cases[0].varied == "" and cases[0].label == "f([3, 1, 2], 0.5, 'cd')"
    labels = [c.label for c in cases]
    assert "f([], 0.5, 'cd')" in labels and "f([3, 1, 2], nan, 'cd')" in labels and "f([3, 1, 2], 0.5, None)" in labels
    assert "f([3, 1, 2], 0.5, 'àé漢🙂')" in labels and "f([3, 3, 3], 0.5, 'cd')" in labels
    for case in cases[1:]:                                            # exactly one parameter differs from the base
        differing = sum(a != b for a, b in zip(case.args, cases[0].args))
        assert differing == 1, case.label
    assert len(inputs.edge_cases(signature, "f", max_cases=7)) == 7
    round_robin = inputs.edge_cases(signature, "f", max_cases=4)
    assert {c.varied for c in round_robin[1:]} == {"items", "scale", "name"}
    json.dumps([c.to_dict() for c in cases])                          # JSON-describable
    heavy = [c for c in inputs.edge_cases(_signature("def g(text: str): pass"), "g") if c.heavy]
    assert heavy and heavy[0].label == f"g('a'*{inputs.LONG_TEXT})"


def test_a_skipped_default_does_not_shift_later_positional_values():
    # review 2026-10-29: f(items, key=lambda x: x, reverse=False) was called f([3, 1, 2], False)
    base = inputs.edge_cases(_signature("def f(items: list[int], key=lambda x: x, reverse=False): pass"), "f")[0]
    assert len(base.args) == 1
    assert list(base.kwargs) == ["reverse"] and "reverse=" in base.label
    skipped = _signature("def g(a: int, key=lambda x: x, n: int = 2, /): pass")
    assert "positional-only" in skipped.skip_reason
    assert not _signature("def h(a: int, key=lambda x: x, /, n: int = 2): pass").skip_reason


def test_sized_plan_and_the_script_rebuilds_values():
    script = _script_module()
    plan = inputs.sized_plan(_signature("def f(a: list[int], b: list[int], k: int): pass"), "f")
    assert plan.sized_params == ["a", "b"]                            # collections grow together (n*m shows)
    template = plan.template()
    args = [script.build(spec, 50) for spec in template["args"]]
    assert len(args[0]) == 50 and len(args[1]) == 50 and args[2] == 2      # normal values (3, 1, 2)
    assert args == [script.build(spec, 50) for spec in template["args"]]  # fixed seed: deterministic
    int_plan = inputs.sized_plan(_signature("def fib(n: int): pass"), "fib")
    assert int_plan.sized_params == ["n"] and int_plan.case(64).args == [{"k": "v", "v": 64}]
    assert inputs.sized_plan(_signature("def f(x: float): pass"), "f") is None
    values = {c.label: [script.build(s) for s in c.args] for c in
              inputs.edge_cases(_signature("def f(x: float, d: dict[str, int], b: bytes): pass"), "f", 60)}
    import math
    base = "{'abc': 3, 'b': 1}"
    assert math.isnan(values[f"f(nan, {base}, b'cd')"][0])
    assert str(values[f"f(-0.0, {base}, b'cd')"][0]) == "-0.0"
    assert values["f(2.5, {}, b'cd')"][1] == {} and values["f(2.5, {'': 3}, b'cd')"][1] == {"": 3}
    assert len(values["f(2.5, dict(1000 random items), b'cd')"][1]) == 1000
    assert values[f"f(2.5, {base}, b'\\x00\\xff')"][2] == b"\x00\xff"
    assert values[f"f(2.5, {base}, b'a'*{inputs.LONG_TEXT})"][2] == b"a" * inputs.LONG_TEXT


# --------------------------------------------------------------------------- #
# The standalone script on a tmp project (plain subprocess, no sandbox)
# --------------------------------------------------------------------------- #

def _project(tmp_path: Path, code: str = CODE, name: str = "calc.py") -> Path:
    root = tmp_path / "project"
    (root / Path(name).parent).mkdir(parents=True, exist_ok=True)
    (root / name).write_text(code, encoding="utf-8")
    return root


def _run_script(root: Path, changes, modes=("edge", "complexity", "differential"), **options):
    """select -> config -> `python probe_script.py config.json` -> analyse."""
    opts = ProbeOptions(**{**FAST, **options})
    targets, skipped = select_targets(root, changes, max_functions=20)
    folder = root.parent / "job"
    folder.mkdir(exist_ok=True)
    config = build_config(root, targets, folder, opts, modes)
    (folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
    run = subprocess.run([sys.executable, str(PROBE_SCRIPT), str(folder / "config.json")], cwd=root,
                         capture_output=True, text=True, timeout=120, env={"PYTHONHASHSEED": "0", "PATH": "/usr/bin:/bin"})
    assert run.returncode == 0, run.stdout + run.stderr
    data = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    assert data["done"]
    return analyse(config, data, opts, targets), data


def _of(report: ProbeReport, function: str, kind: str | None = None) -> list[ProbeFinding]:
    return [f for f in report.findings if f.function.endswith(":" + function) and (kind is None or f.kind == kind)]


def test_edge_crashes_deliberate_errors_guesses_and_timeouts(tmp_path):
    root = _project(tmp_path)
    report, data = _run_script(root, [(root / "calc.py", None)], modes=("edge",))
    crash, = _of(report, "first")
    assert crash.kind == EDGE_CRASH and crash.severity == "warning" and crash.line == 5
    assert "first([]) -> IndexError" in crash.text and "`return items[0]`" in crash.text
    assert not _of(report, "checked")                                 # deliberate `raise ValueError`
    entry = next(t for t in data["targets"] if t["id"].endswith(":checked"))
    assert any(c["new"].get("origin") == "raise" and c["new"]["e"] == "ValueError" for c in entry["cases"])
    assert not _of(report, "keys_of")                                 # guessed type (list) has no .keys(): ours
    assert "inputs not understood" in report.summaries["calc.py:keys_of"]
    timeout, = _of(report, "spin", TIMEOUT)
    assert "spin(" in timeout.text and "infinite loop" in timeout.text
    kinds = {f.text.split(" -> ")[1].split(":")[0] for f in _of(report, "mean", EDGE_CRASH)}
    assert {"TypeError", "ZeroDivisionError"} <= kinds               # Optional declared: mean(None) is a bug
    assert not _of(report, "total") and not _of(report, "dedupe")
    note = report.note(1500)
    assert note.startswith("Runtime probes") and "CRASH first([])" in note and len(note) <= 1500


def test_complexity_flags_quadratic_and_not_linear(tmp_path):
    root = _project(tmp_path)
    report, _ = _run_script(root, [(root / "calc.py", None)], modes=("complexity",))
    for name in ("dedupe", "count_pairs"):
        slow, = _of(report, name, COMPLEXITY)
        assert "O(n^2)" in slow.text and "Typical fixes" in slow.text, slow.text
    assert not _of(report, "total", COMPLEXITY)
    # Real timings (CPU time: a loaded machine no longer bends an O(n^2) into "O(n^3)"): a busy machine can still put
    # a linear function a little above exponent 1 ("O(n log n)"); it is never classified as super-linear (flagged)
    summary = report.summaries["calc.py:total"]
    assert any(label in summary for label in ("O(n)", "O(n log n)", "too fast")), summary
    assert "O(n^2)" not in summary and "O(n^3)" not in summary
    assert not _of(report, "first", COMPLEXITY)


def test_complexity_first_size_too_slow(tmp_path):
    code = "def fib(n: int) -> int:\n    return n if n < 2 else fib(n - 1) + fib(n - 2)\n"
    root = _project(tmp_path, code, "fibo.py")
    report, _ = _run_script(root, [(root / "fibo.py", None)], modes=("complexity",), complexity_cap_s=0.2)
    slow, = _of(report, "fib", COMPLEXITY)
    assert "n=128" in slow.text and "did not finish within 0.2 s" in slow.text     # the cap, not the CPU time spent


def test_differential_reports_changed_return_value_in_a_package(tmp_path):
    new = textwrap.dedent('''\
        from .helpers import LIMIT


        def clamp(x: int, lo: int, hi: int) -> int:
            return max(lo, min(x, hi))


        def label(n: int) -> str:
            return "big" if n > LIMIT else "small"
        ''')
    old = new.replace("return max(lo, min(x, hi))", "return x if x <= hi else hi").replace("n > LIMIT", "n >= LIMIT")
    root = _project(tmp_path, new, "pkg/ranges.py")
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "helpers.py").write_text("LIMIT = 3\n", encoding="utf-8")
    report, _ = _run_script(root, [(root / "pkg" / "ranges.py", old)], modes=("differential",))
    clamp, = _of(report, "clamp", BEHAVIOUR_CHANGE)
    assert clamp.severity == "info" and "clamp(-1, 1, 2): -1 -> 1" in clamp.text
    changed, = _of(report, "label", BEHAVIOUR_CHANGE)
    assert "label(3): 'big' -> 'small'" in changed.text
    note = report.note()
    assert "Behaviour changes of this turn (old -> new): confirm each is intended:" in note


def test_differential_ignores_non_deterministic_functions(tmp_path):
    new = "import random\n\n\ndef roll(n: int) -> float:\n    return random.random() + n\n"
    old = new.replace("+ n", "- n")
    root = _project(tmp_path, new, "dice.py")
    report, _ = _run_script(root, [(root / "dice.py", old)], modes=("differential",))
    assert not report.findings and "nothing comparable" in report.summaries["dice.py:roll"]


# --------------------------------------------------------------------------- #
# Selection, analysis units, report
# --------------------------------------------------------------------------- #

def test_selection_of_changed_functions(tmp_path):
    old = textwrap.dedent('''\
        def same(x: int) -> int:
            return x


        def edited(x: int) -> int:
            return x + 1


        class Box:
            def area(self):
                return 1

            @staticmethod
            def parse(text: str) -> int:
                return int(text)
        ''')
    new = old.replace("return x + 1", "return x + 2").replace("return int(text)", "return int(text.strip())") + \
        textwrap.dedent('''\


        def added(items: list[int]) -> int:
            return len(items)


        def writer(path: str) -> None:
            with open(path, "w") as handle:
                handle.write("x")


        def __getattr__(name):
            return name


        def _helper(n: int) -> int:
            return n
        ''')
    rows = {name: changed for name, _, _, _, _, changed in changed_functions(old, new)}
    assert rows["same"] is False and rows["edited"] and rows["added"] and rows["Box.parse"]
    root = _project(tmp_path, new, "mod.py")
    (root / "test_mod.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    targets, skipped = select_targets(root, [(root / "mod.py", old), (root / "test_mod.py", None)], max_functions=8)
    assert [t.qualname for t in targets] == ["edited", "Box.parse", "added", "_helper"]   # public first
    assert {t.qualname: t.differential for t in targets} == {"edited": True, "Box.parse": True, "added": False,
                                                             "_helper": False}
    text = " | ".join(skipped)
    assert "mod.py:writer: side effects (calls `open`)" in text and "dunder" in text
    assert "Box.area: needs an instance" not in text                 # unchanged: not even considered
    capped, more = select_targets(root, [(root / "mod.py", old)], max_functions=2)
    assert len(capped) == 2 and any("cap of 2" in s for s in more)
    scripted = _project(tmp_path / "s", "def run(n: int):\n    return n\n\nrun(3)\n", "script.py")
    none, why = select_targets(scripted, [(scripted / "script.py", None)])
    assert not none and "runs code at import" in why[0]


def test_parse_target():
    assert parse_target("pkg/calc.py:dedupe") == ("pkg/calc.py", "dedupe")
    assert parse_target("calc.py::Box.parse") == ("calc.py", "Box.parse")
    assert parse_target("calc.py:dedupe()") == ("calc.py", "dedupe")
    assert parse_target("calc.py") == ("", "") and parse_target("calc.py:bad name") == ("", "")


def test_fit_growth_is_robust():
    quadratic = [{"n": n, "s": 1e-8 * n * n} for n in (256, 512, 1024, 2048, 4096)]
    fit = fit_growth(quadratic)
    assert abs(fit.exponent - 2) < 0.01 and fit.label == "O(n^2)"
    noisy = [{"n": n, "s": 2e-7 * n * f} for n, f in zip((256, 512, 1024, 2048, 4096), (1.0, 1.6, 0.8, 1.3, 1.0))]
    assert fit_growth(noisy).label in ("O(n)", "O(n log n)")
    assert fit_growth([{"n": 256, "s": 1e-8}, {"n": 512, "s": 1e-8}, {"n": 1024, "s": 1e-8}]).too_fast
    target = {"id": "m.py:f", "complexity": {"params": ["items"], "label": "f(list(n))"}}
    flagged, _ = complexity_findings(target, {"points": quadratic})
    assert flagged and "~O(n^2)" in flagged[0].text
    linear = [{"n": n, "s": 1e-7 * n} for n in (256, 512, 1024, 2048, 4096)]
    assert complexity_findings(target, {"points": linear})[0] == []
    small_quadratic = [{"n": n, "s": 1e-13 * n * n} for n in (256, 512, 1024, 2048, 4096)]
    assert complexity_findings(target, {"points": small_quadratic})[0] == []      # still fast at n=100 000
    # A call stopped by the cap while it had little CPU (a busy machine): its lower bound never lowers the growth
    starved = quadratic[:4] + [{"n": 4096, "s": 0.01, "timeout": True}]
    assert fit_growth(starved[:4] + [dict(starved[4], timeout=False)]).exponent < 1.7    # as a measurement: too low
    fit = fit_growth(starved)
    assert abs(fit.exponent - 2) < 0.01 and abs(fit.robust - 2) < 0.01 and fit.label == "O(n^2)"
    flagged, _ = complexity_findings(target, {"points": starved})
    assert flagged and "~O(n^2)" in flagged[0].text and ">= 0.01 s at n=4096" in flagged[0].text
    steep = quadratic[:4] + [{"n": 4096, "s": 50.0, "timeout": True}]                # a lower bound still raises it
    assert fit_growth(steep).exponent > 2.5


def test_note_respects_the_budget_and_orders_warnings_first():
    report = ProbeReport(probed=["m.py:f"])
    report.findings = [ProbeFinding(BEHAVIOUR_CHANGE, "info", "m.py:f", "m.py:f (1 of 3 inputs): f(1): 1 -> 2")] + \
        [ProbeFinding(EDGE_CRASH, "warning", "m.py:f", f"f({i}) -> IndexError: x" + " pad" * 30) for i in range(40)]
    note = report.note(700)
    assert len(note) <= 700 and note.splitlines()[1].startswith("- CRASH") and note.endswith("more)")
    assert ProbeReport().note() == ""
    assert "no behaviour change" in ProbeReport(probed=["m.py:f"]).note()
    json.dumps(report.to_dict())


# --------------------------------------------------------------------------- #
# probe_changes / probe_function with an injected executor
# --------------------------------------------------------------------------- #

def test_probe_changes_end_to_end_with_injected_executor(tmp_path):
    root = _project(tmp_path)
    old = CODE.replace("return items[0]", "return items[0] if items else 0")
    calls = []

    async def executor(command, cwd, timeout_s, env):
        calls.append((command, timeout_s, env))
        return await local_executor(command, cwd, timeout_s, env)

    report = asyncio.run(probe_changes(None, root, [(root / "calc.py", old)], options=ProbeOptions(**FAST),
                                       executor=executor, work_dir=tmp_path / "job"))
    assert report.probed == ["calc.py:first"] and not report.not_run
    (command, timeout_s, env), = calls
    assert command[1].endswith("probe_script.py") and env["PYTHONHASHSEED"] == "0" and timeout_s <= 40 + 15
    assert (tmp_path / "job" / "previous" / "calc.py").read_text() == old
    assert _of(report, "first", EDGE_CRASH)
    change, = _of(report, "first", BEHAVIOUR_CHANGE)
    assert "first([]): 0 -> raises IndexError" in change.text
    # probe_function: one function, changed or not, with an explicit original
    single = asyncio.run(probe_function(None, root, "calc.py:dedupe", ["complexity"], options=ProbeOptions(**FAST),
                                        executor=local_executor, work_dir=tmp_path / "job2"))
    assert single.probed == ["calc.py:dedupe"] and _of(single, "dedupe", COMPLEXITY)
    missing = asyncio.run(probe_function(None, root, "calc.py:nope", options=ProbeOptions(**FAST),
                                         executor=local_executor, work_dir=tmp_path / "job3"))
    assert not missing.probed and "not found" in missing.skipped[0]


def test_probe_changes_never_raises(tmp_path):
    root = _project(tmp_path)

    async def broken(command, cwd, timeout_s, env):
        raise RuntimeError("boom")

    report = asyncio.run(probe_changes(None, root, [(root / "calc.py", None)], options=ProbeOptions(**FAST),
                                       executor=broken, work_dir=tmp_path / "job"))
    assert "internal error" in report.not_run and report.note() == ""

    async def silent(command, cwd, timeout_s, env):
        return 137, "Killed"

    report = asyncio.run(probe_changes(None, root, [(root / "calc.py", None)], options=ProbeOptions(**FAST),
                                       executor=silent, work_dir=tmp_path / "job2"))
    assert "wrote no result (exit code 137)" in report.not_run


# --------------------------------------------------------------------------- #
# The tool through the real sandbox
# --------------------------------------------------------------------------- #

def _context(services, conversation_id="probe-chat"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture()
def spy_sandbox(monkeypatch):
    from engine.sandbox import core as sandbox

    plans, runs = [], []
    real_plan, real_run = sandbox.plan_for, sandbox.run_sandboxed

    def plan_for(context, **kwargs):
        plan = real_plan(context, **kwargs)
        plans.append((kwargs, plan))
        return plan

    async def run_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        runs.append((plan, command, timeout_s))
        return await real_run(plan, command, cwd, timeout_s, **kwargs)

    monkeypatch.setattr(sandbox.plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", run_sandboxed)
    return plans, runs


def test_tool_probes_a_function_in_the_sandbox(services, spy_sandbox):
    from engine.tools.code.probe import ProbeFunctionTool

    plans, runs = spy_sandbox
    services.settings.agent.python_executable = sys.executable
    services.settings.agent.probe_complexity_sizes = [128, 256, 512, 1024, 2048]
    services.settings.agent.probe_call_timeout_s = 0.5
    context = _context(services)
    (context.workspace / "calc.py").write_text(CODE, encoding="utf-8")
    tool = ProbeFunctionTool()
    assert len(tool.description) < 300
    result = asyncio.run(tool.run({"target": "calc.py:first", "modes": ["edge"]}, context))
    assert result.ok, result.output
    assert "CRASH first([]) -> IndexError" in result.output and "edge: " in result.output
    (kwargs, plan), = plans
    assert kwargs["purpose"] == "tests" and kwargs["network"] is False and kwargs["include_project"] is False
    (_, command, timeout), = runs
    assert command[1].endswith("probe_script.py") and "/probes/run-" in command[1]
    bad = asyncio.run(tool.run({"target": "calc.py"}, context))
    assert not bad.ok and "path/to/file.py:function_name" in bad.output
