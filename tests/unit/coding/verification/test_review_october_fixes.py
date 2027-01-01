"""
Regression tests of the coding-agent review of 2026-10-29 (engine/coding/verification and neighbours): runs that
executed no test, twin patches, test-file names, JSON with trailing text, Go build output, govulncheck levels,
cargo summaries, line splitting, selections and the smaller parsers.
"""

from __future__ import annotations

from engine.coding.verification.evidence import RunRecord


def test_an_exit_zero_run_without_tests_proves_nothing():
    go = RunRecord(kind="test", source="impact", command="go test ./...", framework="go", exit_code=0)
    cargo = RunRecord(kind="test", source="impact", command="cargo test", framework="cargo", exit_code=0)
    assert go.no_tests and cargo.no_tests
    assert not RunRecord(kind="test", source="impact", command="go test", framework="go", exit_code=0,
                         passed=["./::TestA"]).no_tests
    assert not RunRecord(kind="test", source="shell", command="make test", exit_code=0).no_tests   # unknown


def test_the_before_symbol_check_reads_the_original_modules(tmp_path):
    from engine.coding.verification import symbol_check

    (tmp_path / "b.py").write_text("def other():\n    pass\n", encoding="utf-8")         # the turn removed foo
    original_a = "from b import foo\n\nfoo()\n"
    (tmp_path / "a.py").write_text(original_a + "x = 1\n", encoding="utf-8")
    originals = {"a.py": original_a, "b.py": "def foo():\n    pass\n", "c.py": None}
    today = symbol_check.symbol_problems(tmp_path, "a.py", original_a, symbol_check.ProjectModules(tmp_path))
    then = symbol_check.symbol_problems(tmp_path, "a.py", original_a, symbol_check.OriginalModules(tmp_path, originals))
    assert today and not then                     # the break is new: it is no longer hidden as "already there"
    (tmp_path / "c.py").write_text("def made():\n    pass\n", encoding="utf-8")
    assert symbol_check.OriginalModules(tmp_path, originals).info("c") is None          # created in the turn


def test_testing_helpers_are_not_test_files():
    from engine.coding.verification.impact import is_test_file

    assert not is_test_file("pkg/testing.py") and not is_test_file("pkg/testdata.py")
    assert is_test_file("tests/test_a.py") and is_test_file("a_test.py") and is_test_file("app/tests.py")


def test_json_in_ignores_text_after_the_value():
    from engine.coding.verification.security.common import _json_in

    assert _json_in('Scanning...\n{"results": [1]}\nDone in 2.1 s') == {"results": [1]}
    assert _json_in('[{"a": 1}]\n1 finding') == [{"a": 1}] and _json_in("no json here") is None


def test_security_read_keeps_latin1_text_and_drops_binary(tmp_path):
    from engine.coding.verification.security.common import _read

    (tmp_path / "a.py").write_bytes("password = 'caf\xe9'\n".encode("latin-1"))
    (tmp_path / "b.bin").write_bytes(b"\x89PNG\x00\x01")
    assert "password" in _read(tmp_path / "a.py") and _read(tmp_path / "b.bin") is None


def test_go_build_output_events_carry_the_compile_error():
    import json

    from engine.coding.verification.frameworks import parse_go_json

    events = [{"ImportPath": "example.com/m/calc [example.com/m/calc.test]", "Action": "build-output",
               "Output": "# example.com/m/calc\n"},
              {"ImportPath": "example.com/m/calc [example.com/m/calc.test]", "Action": "build-output",
               "Output": "calc/calc.go:3:9: undefined: nope\n"},
              {"ImportPath": "example.com/m/calc [example.com/m/calc.test]", "Action": "build-fail"},
              {"Action": "start", "Package": "example.com/m/calc"},
              {"Action": "output", "Package": "example.com/m/calc", "Output": "FAIL\texample.com/m/calc [build failed]\n"},
              {"Action": "fail", "Package": "example.com/m/calc", "Elapsed": 0, "FailedBuild": "example.com/m/calc"}]
    outcome = parse_go_json("\n".join(json.dumps(e) for e in events), "example.com/m")
    assert outcome.statuses == {"./calc::[package]": "error"}
    assert "undefined: nope" in outcome.failures["./calc::[package]"]


def test_govulncheck_is_high_only_when_the_symbol_is_called():
    import json

    from engine.coding.verification.security.vulnerabilities import parse_govulncheck

    def finding(osv, **trace):
        return json.dumps({"finding": {"osv": osv, "trace": [{"module": "golang.org/x/net", "version": "v1", **trace}]}})

    text = "\n".join([finding("GO-1"), finding("GO-2"), finding("GO-2", package="golang.org/x/net/html"),
                      finding("GO-3", package="p"), finding("GO-3", package="p", function="Parse")])
    assert {v.id: v.severity for v in parse_govulncheck(text)} == {"GO-1": "low", "GO-2": "medium", "GO-3": "high"}


def test_dotnet_transitive_rows_and_continuation_lines():
    from engine.coding.verification.security.vulnerabilities import parse_dotnet

    output = ("Project `app` has the following vulnerable packages\n   [net8.0]:\n"
              "   Top-level Package      Requested   Resolved   Severity   Advisory URL\n"
              "   > Newtonsoft.Json      12.0.1      12.0.1     High       https://github.com/advisories/GHSA-5crp\n\n"
              "   Transitive Package      Resolved   Severity   Advisory URL\n"
              "   > System.Text.Json      5.0.0      High       https://github.com/advisories/GHSA-aaaa\n"
              "                                      Moderate   https://github.com/advisories/GHSA-bbbb\n")
    assert [(v.package, v.version, v.severity, v.id) for v in parse_dotnet(output)] == [
        ("Newtonsoft.Json", "12.0.1", "high", "GHSA-5crp"), ("System.Text.Json", "5.0.0", "high", "GHSA-aaaa"),
        ("System.Text.Json", "5.0.0", "medium", "GHSA-bbbb")]


def test_line_numbers_split_on_newlines_only():
    from engine.coding.repo_index.extractors.tree_sitter_generic import _TsSource
    from engine.coding.verification.coverage import changed_lines
    from engine.coding.verification.static_checks.problems import changed_lines as problem_lines

    original = "a = 1\n\x0c\nb = ' '\nc = 3\n"
    current = original.replace("c = 3", "c = 4")
    assert changed_lines(original, current) == [4] and problem_lines(original, current) == {4}
    assert changed_lines(None, current) == [1, 2, 3, 4]
    assert changed_lines("x\r\ny\r\n", "x\ny\nz\n") == [3]
    assert _TsSource(current).lines[3] == "c = 4"


def test_cargo_summaries_of_every_test_binary_count():
    from engine.coding.verification.loop_hooks import run_counts

    output = ("running 2 tests\ntest a ... ok\ntest b ... FAILED\n\n"
              "test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s\n\n"
              "   Doc-tests calc\n\nrunning 0 tests\n\n"
              "test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n")
    assert run_counts(output) == {"passed": 1, "failed": 1, "errors": 0, "skipped": 0}
    assert run_counts("===== 3 passed, 1 failed in 0.2s =====")["failed"] == 1


def test_an_error_in_the_original_copy_is_not_proof_of_a_pre_existing_failure(tmp_path):
    import asyncio
    import sys

    from engine.coding.verification.session import VerificationReport, VerificationSession

    root = tmp_path / "proj"
    root.mkdir()
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store", work_dir=tmp_path / "work")

    async def fake_run(phase, source, **options):
        return RunRecord(kind="test", source=source, command="pytest", framework="pytest", exit_code=1,
                         failed=["t.py::test_a"], errored=["t.py::test_b"], passed=["t.py::test_c"]), None, None

    async def copy_provider():
        return tmp_path, ""

    session._run = fake_run                                   # type: ignore[method-assign]
    verdict = asyncio.run(session._check_in_original(["t.py::test_a", "t.py::test_b", "t.py::test_c"], "final",
                                                     VerificationReport("final"), copy_provider))
    assert verdict == {"t.py::test_a": "pre_existing", "t.py::test_c": "regression"}
    assert session.evidence.baseline_failures == {"t.py::test_a"}
    session.cleanup()


def test_cargo_never_mixes_doc_tests_with_other_targets(tmp_path):
    from engine.coding.verification.frameworks.cargo import cargo_selection

    (tmp_path / "Cargo.toml").write_text('[package]\nname = "calc"\nversion = "0.1.0"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "lib.rs").write_text("", encoding="utf-8")
    assert cargo_selection(tmp_path, None, ["calc(doc)::src/lib.rs - add (line 3)", "calc::tests::a"]) == ["-p", "calc"]
    assert cargo_selection(tmp_path, None, ["calc(doc)::x"]) == ["-p", "calc", "--doc"]
    assert cargo_selection(tmp_path, None, ["calc::tests::a"]) == ["-p", "calc", "--lib"]


def test_the_code_map_names_grammars_as_the_registry_does():
    from engine.coding.analysis.code_map import TREE_SITTER_LANGUAGES
    from engine.coding.analysis.tree_sitter_grammars import INDIVIDUAL_PACKAGES

    assert TREE_SITTER_LANGUAGES[".cs"] == "csharp" and "csharp" in INDIVIDUAL_PACKAGES


def test_spectrum_selection_keeps_options_and_outside_paths_away_from_pytest():
    from engine.coding.analysis.spectrum import selection

    failing = ["-p evil.py::t", "../x/test_a.py::t", "/etc/test_b.py::t", "C:/test_c.py::t", "tests/test_ok.py::t"]
    assert selection(failing, ["--co.py", "tests/test_rel.py"]) == ["tests/test_ok.py", "tests/test_rel.py"]


def test_python_decorator_and_default_calls_count_once():
    from engine.coding.repo_index.extractors.python import _python

    facts = _python("@register(name())\ndef f(x=make()):\n    return run()\n")
    refs = sorted((ref.caller, ref.callee) for ref in facts.refs)
    assert refs == [("", "make"), ("", "name"), ("", "register"), ("f", "run")]


def test_a_rerun_of_one_test_does_not_become_its_files_duration(tmp_path):
    from engine.coding.verification.history import ProjectHistory

    history = ProjectHistory(None, tmp_path)
    history.record_run("pytest", ["tests/test_a.py"], {"tests/test_a.py": 30.0}, 31.0, False, False)
    history.record_run("pytest", [], {"tests/test_a.py": 0.1}, 1.0, False, False, some_tests=True)
    assert history.data["durations"]["pytest"]["tests/test_a.py"] == 30.0


def test_the_pytest_junit_frame_form_is_a_frame():
    from engine.coding.verification.failure_classes import _last_frame

    text = ("    def test_total():\n>       assert total([1]) == 2\nE       assert 1 == 2\n\n"
            "tests/test_cart.py:7: AssertionError")
    assert _last_frame(text) == "tests/test_cart.py"
    assert _last_frame('File "a.py", line 3, in f\n') == "a.py"


def test_a_module_installed_later_is_found_again(tmp_path, monkeypatch):
    import sys

    from engine.coding.verification.frameworks import common, detection

    monkeypatch.setattr(common, "_import_cache", {})
    monkeypatch.setattr(detection, "_import_cache", common._import_cache)
    monkeypatch.syspath_prepend(str(tmp_path))
    assert not detection.python_can_import(sys.executable, "late_module_review")
    (tmp_path / "late_module_review.py").write_text("", encoding="utf-8")
    assert not detection.python_can_import(sys.executable, "late_module_review")       # cached for a while
    monkeypatch.setattr(detection, "IMPORT_RECHECK_S", 0.0)
    assert detection.python_can_import(sys.executable, "late_module_review")


def test_a_skipped_ctest_is_a_skip():
    from engine.coding.verification.adapters.results import parse_ctest_text

    output = ("1/2 Test #1: unit ...........................   Passed    0.01 sec\n"
              "2/2 Test #2: gpu ............................***Skipped   0.00 sec\n")
    assert parse_ctest_text(output).statuses == {"ctest::unit": "passed", "ctest::gpu": "skipped"}


def test_semgrep_findings_without_login_get_their_own_line_as_snippet(tmp_path):
    import asyncio
    import json

    from engine.coding.verification.security.gate import SecurityGate
    from engine.coding.verification.security.outcome import SecurityOutcome
    from engine.coding.verification.security.sast import parse_semgrep

    gate = SecurityGate(tmp_path, work_dir=tmp_path / "work")
    files = {"app.py": "eval(a)\nx = 1\neval(b)\n"}

    async def run_tool(outcome, area, name, command, cwd, allowance, charge):
        results = [{"check_id": "r.eval", "path": "app.py", "start": {"line": n}, "extra": {"lines": "requires login"}}
                   for n in (1, 3)]
        return 1, json.dumps({"results": results})

    gate._run_tool = run_tool                                 # type: ignore[method-assign]
    issues = asyncio.run(gate._tool_issues(SecurityOutcome(), "semgrep", "semgrep", files, parse_semgrep, tmp_path,
                                           lambda: 60.0, lambda seconds: None))
    assert [i.snippet for i in issues] == ["eval(a)", "eval(b)"] and len({i.key() for i in issues}) == 2


def test_ddmin_reports_which_copy_of_a_repeated_line_it_kept():
    import asyncio

    from engine.coding.assist.minimize import ddmin

    async def test(candidate):
        return "fail" if candidate[-2:] == ["a\n", "b\n"] else "pass"

    result = asyncio.run(ddmin(["a\n", "a\n", "b\n"], test))
    assert result.minimal == ["a\n", "b\n"] and result.kept == [1, 2]       # the second "a", not the first
