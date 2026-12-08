"""
L5.3c - the standalone runtime probe script (engine/coding/assist/probes/probe_script.py) run in-process, so its
lines are measured (the neighbour test_assist_probes.py runs it as a subprocess):

  - value specs rebuilt (scalars, repeats, bytes, containers, sized collections) and random shapes generated;
  - imports by dotted name / by file / the old version inside its package, qualified names resolved;
  - one call: return, exception, timeout by the per-call alarm, coroutines and generators settled, output discarded;
  - exception origin (raise / assert / operation / deeper / call), outcome records, the differential comparison;
  - edge cases, the old -> new differential, complexity timings (cap, raise, timeout), the result file, main().
"""

from __future__ import annotations

import json
import math
import os
import random
import signal
import sys
import textwrap
import threading
import time

import pytest

from engine.coding.assist.probes import probe_script as ps

V = {"k": "v", "v": 3}


@pytest.fixture
def alarm():
    previous = signal.getsignal(signal.SIGALRM)
    yield ps.Alarm()
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, previous)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A tmp project with a package `pkg` (module calc.py using a relative import) and a loose script."""
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "helpers.py").write_text("FACTOR = 2\n\ndef check(x):\n    raise ValueError('bad')\n",
                                             encoding="utf-8")
    (root / "pkg" / "calc.py").write_text(textwrap.dedent('''\
        from .helpers import FACTOR, check


        def double(x):
            return x * FACTOR


        def first(items):
            return items[0]


        def validate(x):
            if x < 0:
                raise ValueError("negative")
            assert x != 1, "one"
            return x


        def via_helper(x):
            return check(x)


        def deeper(text):
            return int(text)


        def slow(n):
            time.sleep(5)


        def quadratic(n):
            return sum(i * j for i in range(n) for j in range(n))


        class Box:
            class Inner:
                @staticmethod
                def size(x):
                    return len(x)


        import time
        '''), encoding="utf-8")
    old = tmp_path / "old_calc.py"
    old.write_text("from .helpers import FACTOR\n\ndef double(x):\n    return x * FACTOR + 1\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [str(root)] + list(sys.path))
    yield root, old
    for name in [n for n in sys.modules if n == "pkg" or n.startswith("pkg.") or "__carlegid_" in n]:
        sys.modules.pop(name, None)


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #

def test_build_every_spec_kind():
    assert ps.build(V) == 3 and ps.build({"k": "f", "v": "1.5"}) == 1.5
    assert ps.build({"k": "rep", "s": "ab", "n": 2}) == "abab"
    assert ps.build({"k": "rep", "s": "é", "n": 2, "bytes": True}) == "éé".encode()
    assert ps.build({"k": "b", "hex": "00ff"}) == b"\x00\xff"
    assert ps.build({"k": "size"}, n=7) == 7
    assert ps.build({"k": "tuple", "items": [V, V]}) == (3, 3)
    assert ps.build({"k": "frozenset", "items": [V, V]}) == frozenset({3})
    assert ps.build({"k": "dict", "items": [[{"k": "v", "v": "a"}, V]]}) == {"a": 3}
    assert ps.build({"k": "sized", "shape": {"t": "list", "of": {"t": "int"}}}, n=4) == \
        ps.build({"k": "sized", "shape": {"t": "list", "of": {"t": "int"}}, "n": 4})
    assert len(ps.build({"k": "sized", "shape": {"t": "str"}, "n": 9})) == 9
    with pytest.raises(ValueError, match="unknown value spec"):
        ps.build({"k": "nope"})


def test_generate_shapes():
    rng = random.Random(1)
    assert ps.generate({"t": "optional", "of": {"t": "union", "of": [{"t": "int"}, {"t": "str"}]}}, 5, rng) == 5
    assert len(ps.generate({"t": "bytes"}, 6, rng)) == 6
    mapping = ps.generate({"t": "dict", "key": {"t": "float"}, "value": {"t": "bool"}}, 3, rng)
    assert list(mapping) == [0.0, 1.0, 2.0] and all(isinstance(v, bool) for v in mapping.values())
    assert len(ps.generate({"t": "set", "of": {"t": "int"}}, 10, rng)) == 10
    small = ps.generate({"t": "set", "of": {"t": "literal", "values": [1]}}, 5, rng)
    assert small == {1}                                     # gives up after a bounded number of attempts
    pairs = ps.generate({"t": "list", "items": [{"t": "int"}, {"t": "str"}]}, 2, rng)
    assert len(pairs) == 2 and isinstance(pairs[0], tuple) and isinstance(pairs[0][1], str)
    assert isinstance(ps.generate({"t": "tuple", "of": {"t": "float"}}, 3, rng), tuple)
    assert ps.generate({"t": "literal", "values": []}, 3, rng) is None


def test_keys_and_elements():
    rng = random.Random(2)
    assert ps._key({"t": "int"}, 4) == 4 and ps._key({"t": "bytes"}, 1) == b"k1" and ps._key({"t": "str"}, 2) == "k2"
    assert len(ps.element({"t": "str"}, rng, 9)) == 5 and len(ps.element({"t": "bytes"}, rng, 9)) == 4
    assert isinstance(ps.element({"t": "set", "of": {"t": "int"}}, rng, 3), set)
    assert len(ps.element({"t": "list", "of": {"t": "int"}}, rng, 3)) == 3
    assert len(ps.element({"t": "tuple", "of": {"t": "int"}}, rng, 3)) == 3
    assert ps.element({"t": "tuple", "items": [{"t": "bool"}]}, rng, 3)[0] in (True, False)
    assert set(ps.element({"t": "dict", "key": {"t": "int"}, "value": {"t": "int"}}, rng, 3)) == {0, 1}
    assert 0 <= ps.element({"t": "float"}, rng, 0) < 1
    assert ps.element({"t": "object"}, rng, 3) is None


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

def test_prepare_path_puts_root_and_src_first(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    here = os.path.dirname(ps.SELF)
    monkeypatch.setattr(sys, "path", [here, "/elsewhere"])
    ps.prepare_path(str(tmp_path))
    assert sys.path == [str(tmp_path), str(tmp_path / "src"), "/elsewhere"]
    bare = tmp_path / "bare"
    bare.mkdir()
    ps.prepare_path(str(bare))
    assert sys.path[0] == str(bare)


def test_imports_new_by_name_by_file_and_old(project):
    root, old_file = project
    calc = str(root / "pkg" / "calc.py")
    module = ps.import_new("pkg.calc", calc)
    assert module.__name__ == "pkg.calc" and ps.resolve(module, "Box.Inner.size")("abc") == 3
    loose = root / "my-script.py"
    loose.write_text("def f():\n    return 1\n", encoding="utf-8")
    assert ps.import_new("", str(loose)).__name__ == "__carlegid_probe_my_script"
    assert ps.import_new("pkg.calc", str(loose)).__name__ == "__carlegid_probe_my_script"   # name is another file
    assert ps.import_new("no_such_pkg.mod", str(loose)).f() == 1                          # import fails: by file
    with pytest.raises(ModuleNotFoundError):
        ps.import_new("no_such_pkg.mod", str(root / "missing.py"))
    old = ps.import_old("pkg.calc", str(old_file))
    assert old.__name__ == "pkg.__carlegid_old_calc" and old.double(2) == 5
    assert ps.import_old("broken_pkg.calc", str(loose)).__name__ == "__carlegid_old_calc"
    assert ps.import_old("", str(loose)).__name__ == "__carlegid_old_my_script"


def test_load_file_errors(tmp_path):
    with pytest.raises(ImportError, match="cannot load"):
        ps._load_file("__carlegid_x", str(tmp_path / "notes.txt"))
    bad = tmp_path / "bad.py"
    bad.write_text("raise RuntimeError('at import')\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        ps._load_file("__carlegid_bad", str(bad))
    assert "__carlegid_bad" not in sys.modules


# --------------------------------------------------------------------------- #
# One call and its outcome
# --------------------------------------------------------------------------- #

def test_invoke_return_exception_timeout_and_settling(alarm):
    assert alarm.enabled
    noisy = lambda x: print("hidden") or x + 1               # noqa: E731
    assert ps.invoke(noisy, [1], {}, alarm, 1.0) == ("ret", 2)

    async def coroutine():
        return "awaited"

    def generator():
        yield from range(5000)

    assert ps.invoke(coroutine, [], {}, alarm, 1.0) == ("ret", "awaited")
    assert ps.invoke(generator, [], {}, alarm, 1.0)[1] == list(range(ps.GENERATOR_ITEMS))
    kind, exc = ps.invoke(lambda: 1 / 0, [], {}, alarm, 1.0)
    assert kind == "exc" and isinstance(exc, ZeroDivisionError)
    assert ps.invoke(lambda: time.sleep(2), [], {}, alarm, 0.05) == ("timeout", None)

    def interrupted():
        raise KeyboardInterrupt

    kind, exc = ps.invoke(interrupted, [], {}, alarm, 1.0)
    assert kind == "exc" and isinstance(exc, KeyboardInterrupt)
    alarm.fired = True
    assert ps.invoke(interrupted, [], {}, alarm, 1.0) == ("timeout", None)


def test_alarm_without_setitimer_uses_a_timer_thread(monkeypatch, python_sigint):
    monkeypatch.delattr(signal, "setitimer")
    fallback = ps.Alarm()
    assert not fallback.enabled and fallback.fallback
    assert ps.invoke(lambda: time.sleep(2), [], {}, fallback, 0.05) == ("timeout", None)
    fallback.arm(5)
    fallback.disarm()
    assert fallback._timer is None
    result = {}
    worker = threading.Thread(target=lambda: result.setdefault("a", ps.Alarm()))
    worker.start()
    worker.join()
    off = result["a"]
    assert not off.enabled and not off.fallback
    off.arm(1)
    off.disarm()


def _exception(function, *args):
    try:
        function(*args)
    except BaseException as exc:                             # noqa: BLE001 - every kind is classified
        return exc
    raise AssertionError("no exception")


def test_origin_of_each_kind(project):
    root, _ = project
    calc = ps.import_new("pkg.calc", str(root / "pkg" / "calc.py"))
    target, real_root = os.path.realpath(calc.__file__), os.path.realpath(str(root))
    assert ps.origin_of(_exception(calc.validate, -1), target, real_root)[0] == "raise"
    origin, line, code = ps.origin_of(_exception(calc.validate, 1), target, real_root)
    assert origin == "assert" and code.startswith("assert") and line > 0
    assert ps.origin_of(_exception(calc.first, []), target, real_root)[:1] == ("operation",)
    assert ps.origin_of(_exception(calc.via_helper, 1), target, real_root)[0] == "raise"   # project helper raises
    assert ps.origin_of(_exception(calc.deeper, "x"), target, real_root)[0] == "operation"
    assert ps.origin_of(_exception(json.loads, "{"), target, real_root) == ("call", None, "")
    plain = ValueError("never raised")
    assert ps.origin_of(plain, target, real_root) == ("call", None, "")
    library = _exception(lambda: calc.Box.Inner.size(None))
    assert ps.origin_of(library, target, real_root)[0] == "operation"
    wrapped = _exception(lambda: calc.deeper([1]))           # int() rejects a list in a C call: inner frame is own
    assert ps.origin_of(wrapped, target, real_root)[0] == "operation"
    via_lib = _exception(lambda: calc.double(*[]))           # wrong arguments: never entered the function
    assert ps.origin_of(via_lib, target, real_root)[0] == "call"
    assert ps._in_project("/x/site-packages/a.py", "/x") is False and ps._real(None) == ""


def test_origin_deeper_in_another_module(project, tmp_path):
    root, _ = project
    lib = tmp_path / "outside_lib.py"
    lib.write_text("def parse(x):\n    return {}[x]\n", encoding="utf-8")
    caller = root / "uses_lib.py"
    caller.write_text("import outside_lib\n\ndef run(x):\n    return outside_lib.parse(x)\n", encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    module = ps.import_new("uses_lib", str(caller))
    origin, line, code = ps.origin_of(_exception(module.run, "k"), os.path.realpath(str(caller)),
                                      os.path.realpath(str(root)))
    assert (origin, line, code) == ("deeper", 4, "return outside_lib.parse(x)")


def test_short_repr_outcome_and_same():
    class Broken:
        def __repr__(self):
            raise RuntimeError

    text, digest = ps.short_repr(object(), 200)
    assert " at 0x" not in text and len(digest) == 16
    assert ps.short_repr(Broken(), 50)[0] == "<Broken: repr failed (RuntimeError)>"
    assert ps.short_repr("x" * 50, 10)[0].endswith("…") and len(ps.short_repr("x" * 50, 10)[0]) == 10
    assert ps.outcome("timeout", None, "", "", 10) == {"s": "timeout"}
    assert ps.outcome("ret", math.nan, "", "", 10)["special"] == "nan"
    assert ps.outcome("ret", -math.inf, "", "", 10)["special"] == "inf"
    assert "special" not in ps.outcome("ret", 1.0, "", "", 10)
    record = ps.outcome("exc", RecursionError("long text"), "", "", 10)
    assert record["m"] == "maximum recursion depth exceeded" and record["origin"] == "call"
    ret = {"s": "ret", "h": "a"}
    assert ps.same(ret, dict(ret)) and not ps.same(ret, {"s": "ret", "h": "b"})
    assert ps.same({"s": "exc", "e": "X"}, {"s": "exc", "e": "X"}) and not ps.same(ret, {"s": "timeout"})
    assert ps.same({"s": "timeout"}, {"s": "timeout"}) and not ps.same(None, ret)


# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #

def _config(root, **extra):
    config = {"root_real": os.path.realpath(str(root)), "per_call_timeout_s": 0.05, "repr_chars": 40}
    config.update(extra)
    return config


def test_run_cases_edge_differential_skip_and_repeated_timeouts(project, alarm):
    root, old_file = project
    calc = ps.import_new("pkg.calc", str(root / "pkg" / "calc.py"))
    old = ps.import_old("pkg.calc", str(old_file)).double
    target = {"file": calc.__file__, "old_file": str(old_file), "modes": ["edge", "differential"],
              "cases": [{"args": [V], "kwargs": {}}, {"args": [{"k": "zzz"}], "kwargs": {}}]}
    results, current = [], {}
    assert ps.run_cases(target, calc.double, old, alarm, _config(root), time.monotonic() + 30, current, results) == ""
    assert results[0]["new"]["r"] == "6" and results[0]["old"]["r"] == "7" and results[0]["new2"]["r"] == "6"
    assert results[1]["new"]["s"] == "skip" and current["case"] is None
    slow = {"file": calc.__file__, "cases": [{"args": [V], "kwargs": {}}] * 3}
    results = []
    ps.run_cases(slow, calc.slow, None, alarm, _config(root, per_call_timeout_s=0.3), time.monotonic() + 30, {},
                 results)
    assert [r["new"]["s"] for r in results] == ["timeout"] * 3 and "old" not in results[0]
    assert ps.run_cases(slow, calc.slow, None, alarm, _config(root), time.monotonic() - 1, {}, []) == "time budget"


def test_complexity_points_and_stops(project, alarm, monkeypatch):
    root, _ = project
    calc = ps.import_new("pkg.calc", str(root / "pkg" / "calc.py"))
    plan = {"args": [{"k": "size"}], "kwargs": {}, "sizes": [4, 8, 16], "repeats": 2, "time_cap_s": 0.5}
    result = ps.run_complexity({"complexity": plan}, calc.quadratic, alarm, time.monotonic() + 30, {})
    assert [p["n"] for p in result["points"]] == [4, 8, 16] and result["stopped"] == ""
    assert all(p["s"] > 0 for p in result["points"])
    raised = ps.run_complexity({"complexity": dict(plan, args=[V])}, calc.first, alarm, time.monotonic() + 30, {})
    assert raised["stopped"] == "raised" and raised["points"][0]["raised"] == "TypeError"
    timed = ps.run_complexity({"complexity": dict(plan, time_cap_s=0.05)}, calc.slow, alarm, time.monotonic() + 30, {})
    assert timed["stopped"] == "timeout" and timed["points"][0]["timeout"]
    # a call that runs past the cap without the alarm firing (a long C call): one slow point, then stop
    monkeypatch.setattr(ps, "timed_batch", lambda function, calls, alarm, cap: ("ret", None, cap * 2))
    capped = ps.run_complexity({"complexity": dict(plan, time_cap_s=0.01)}, calc.quadratic, alarm,
                               time.monotonic() + 30, {})
    assert capped["stopped"] == "time cap" and len(capped["points"]) == 1
    late = ps.run_complexity({"complexity": plan}, calc.quadratic, alarm, time.monotonic(), {})
    assert late["stopped"] == "time budget" and late["points"] == []


def test_complexity_timings_are_cpu_time(alarm):
    """
    A loaded machine stretches the wall time of long calls more than that of short ones (an O(n^2) function measured
    ~O(n^3) under a load average of 50): the timings count CPU time, so time spent off the CPU is not counted, and a
    timeout (the wall-clock alarm) is a lower bound on that same clock, with the cap kept for the message.
    """
    assert ps.CLOCK is time.process_time                          # POSIX (this module needs SIGALRM)
    kind, _, seconds = ps.timed_batch(lambda: time.sleep(0.05), [((), {})], alarm, 1.0)
    assert kind == "ret" and seconds < 0.025                      # 50 ms asleep, almost no CPU time
    point = ps._measure(lambda n: time.sleep(5), {"args": [V], "kwargs": {}}, 8, 3, 0.05, alarm)
    assert point["timeout"] and point["cap"] == 0.05 and 0 <= point["s"] < 0.025


def test_write_result_retries_and_falls_back(tmp_path, monkeypatch):
    config = {"output": str(tmp_path / "result.json")}
    ps.write_result(config, {"targets": [1], "when": object()})
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["targets"] == [1]
    calls = []

    def flaky(data, **kwargs):
        calls.append(1)
        if len(calls) <= 3:
            raise RuntimeError("dictionary changed size during iteration")
        return '{"ok": true}'

    monkeypatch.setattr(ps.json, "dumps", flaky)
    ps.write_result(config, {})
    assert (tmp_path / "result.json").read_text(encoding="utf-8") == '{"ok": true}' and len(calls) == 4


def test_probe_target_errors_and_modes(project, alarm):
    root, old_file = project
    calc = str(root / "pkg" / "calc.py")
    config = _config(root, deadline=time.monotonic() + 30)
    modules = {}
    missing = ps.probe_target({"id": "t0", "file": calc, "module": "pkg.calc", "qualname": "nope"}, config, alarm,
                              modules, {}, 30)
    assert missing["import_error"].startswith("AttributeError")
    target = {"id": "t1", "file": calc, "module": "pkg.calc", "qualname": "double", "old_file": str(root / "x.py"),
              "modes": ["edge", "differential", "complexity"], "cases": [{"args": [V], "kwargs": {}}],
              "complexity": {"args": [{"k": "size"}], "kwargs": {}, "sizes": [2], "time_cap_s": 0.5}}
    entry = ps.probe_target(target, config, alarm, modules, {}, 30)
    assert "old_import_error" in entry and entry["cases"][0]["new"]["r"] == "6"
    assert entry["complexity"]["points"][0]["n"] == 2 and entry["seconds"] >= 0
    assert list(modules) == [calc]


def test_main_writes_the_result(project, tmp_path, monkeypatch, alarm):
    root, old_file = project
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", sys.stdin)
    monkeypatch.setattr(sys, "path", list(sys.path))
    limit = sys.getrecursionlimit()
    output = tmp_path / "out.json"
    targets = [{"id": "a", "file": str(root / "pkg" / "calc.py"), "module": "pkg.calc", "qualname": "double",
                "old_file": str(old_file), "modes": ["edge", "differential"], "cases": [{"args": [V], "kwargs": {}}]}]
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"root": str(root), "output": str(output), "max_seconds": 20, "targets": targets}),
                      encoding="utf-8")
    try:
        assert ps.main(["probe_script.py", str(config)]) == 0
    finally:
        sys.setrecursionlimit(limit)
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["done"] and data["per_call_timeout"] and data["format"] == ps.FORMAT_VERSION
    case = data["targets"][0]["cases"][0]
    assert case["new"]["r"] == "6" and case["old"]["r"] == "7"
