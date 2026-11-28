"""
Tests of the capability evaluation (scripts/eval/run_eval.py) and of the speed gate / environment facts of the
coding benchmark (scripts/bench/run_coding_bench.py): answer extractors, case validation, think budget, runners
against fake Ollama / engine transports, regrade from a trace, baseline comparison and gate exit code,
busy-GPU warning with a fake nvidia-smi. No real model call.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import httpx
import pytest

from tests.support.script_folders import add_script_folders  # noqa: E402

SCRIPTS = add_script_folders("bench", "eval")
run_eval = importlib.import_module("run_eval")
bench = importlib.import_module("run_coding_bench")


def make_case(**kw):
    base = {"id": "t-1", "suite": "test", "kind": "integer", "difficulty": "easy", "question": "Q?",
            "answer": "4", "source": "original"}
    base.update(kw)
    return base


# --------------------------------------------------------------------------- #
# Extractors
# --------------------------------------------------------------------------- #

def test_letter_extractor():
    letter = run_eval.extract_letter
    assert letter("Reasoning...\nAnswer: C", 4) == "C"
    assert letter("Answer: **b**", 4) == "B"
    assert letter("Answer: A careful look shows D", 4) == "D"         # "A careful" is prose
    assert letter("Answer: not B, the right one is D", 4) == "D"      # rejected distractor
    assert letter("Answer: D, not B", 4) == "D"
    assert letter("I rule out A. Final answer: C", 4) == "C"
    assert letter("<think>Answer: A</think>\nAnswer: B", 4) == "B"    # inline reasoning ignored
    assert letter("The best option is (C).", 4) == "C"               # fallback: last standalone capital
    assert letter("Answer: E", 4) == "?"                              # outside the choices
    assert letter("no letter here", 4) == "?"


def test_integer_extractor():
    integer = run_eval.extract_integer
    assert integer("so 12 and 30...\nAnswer: 401") == "401"
    assert integer("Answer: m+n = 256+37 = 293") == "293"
    assert integer("Answer: 082") == "82"
    assert integer("Answer: 1,000 apples") == "1000"
    assert integer("Answer: -7") == "-7"
    assert integer("Answer: 4\nChecked in 2026 with 12 steps") == "4"  # only the answer line
    assert integer("the result is 98") == "98"                       # fallback: last integer
    assert integer("nothing") == "?"


def test_fraction_extractor_reduces():
    case = make_case(kind="fraction", answer="3/10", aliases=["0.3"])
    for text in ("Answer: 3/10", "Answer: \\frac{3}{10}", "Answer: $\\dfrac{36}{120}$", "Answer: 0.3",
                 "Answer: 36 / 120"):
        got = run_eval.extract_answer(case, text)
        assert got == "3/10", text
        assert run_eval.answer_matches(case, got)
    assert run_eval.normalize_fraction("10/2") == "5"
    assert run_eval.extract_answer(case, "no answer line 3/10") == "?"
    assert not run_eval.answer_matches(case, run_eval.extract_answer(case, "Answer: 1/3"))


def test_exact_and_sequence_extractors():
    exact = make_case(kind="exact", answer="0x2D", aliases=["2D"])
    assert run_eval.answer_matches(exact, run_eval.extract_answer(exact, "Answer: `0x2d`."))
    assert run_eval.answer_matches(exact, run_eval.extract_answer(exact, "**Answer:** 2D"))
    assert not run_eval.answer_matches(exact, run_eval.extract_answer(exact, "Answer: 0x2E"))
    word = make_case(kind="exact", answer="Friday")
    assert run_eval.answer_matches(word, run_eval.extract_answer(word, "Answer:\n\nFriday."))
    seq = make_case(kind="sequence", answer="E, B, D, A, C")
    for text in ("Answer: E, B, D, A, C", "Answer: [E, B, D, A, C]", "Answer: E > B > D > A > C",
                 "Answer: E B D A C", "Answer: <b>E</b>, B, D, A, C."):
        assert run_eval.answer_matches(seq, run_eval.extract_answer(seq, text)), text
    assert not run_eval.answer_matches(seq, run_eval.extract_answer(seq, "Answer: B, E, D, A, C"))


def test_lines_extractor_and_matching():
    case = make_case(kind="lines", answer="5,6", code="\n".join(f"l{i}" for i in range(10)), cwe=["CWE-89"])
    got = run_eval.extract_answer(case, "CWE: CWE-89\nAnswer: line 5")
    assert got == "5" and run_eval.answer_matches(case, got)
    assert run_eval.extract_answer(case, "Answer: 5-6 (CWE-89)") == "5,6"    # the CWE number is not a line
    assert not run_eval.answer_matches(case, run_eval.extract_answer(case, "Answer: 5, 9"))  # 9 is not a flaw
    strict = dict(case, require_all=True)
    assert not run_eval.answer_matches(strict, "5")
    assert run_eval.answer_matches(strict, "5,6")
    assert run_eval.parse_line_spec("3, 7-9 and line 12") == {3, 7, 8, 9, 12}


def test_cwe_and_format_checks():
    assert run_eval.extract_cwe("maybe CWE-79?\nCWE: CWE-89\nAnswer: 5") == "CWE-89"
    assert run_eval.extract_cwe("This is cwe 22 path traversal") == "CWE-22"
    assert run_eval.extract_cwe("nothing") is None
    assert run_eval.format_ok("reasoning\nAnswer: 4\n")
    assert run_eval.format_ok("**Answer:** 4")
    assert not run_eval.format_ok("Answer: 4\nHope this helps")
    graded = run_eval.grade(make_case(kind="lines", answer="5", code="a\nb\nc\nd\ne", cwe=["CWE-89"]),
                            "CWE: CWE-78\nAnswer: 5")
    assert graded["passed"] and graded["cwe"] == "CWE-78" and graded["cwe_ok"] is False


def test_grade_statuses():
    case = make_case()
    assert run_eval.grade(case, "Answer: 4")["status"] == run_eval.PASSED
    assert run_eval.grade(case, "Answer: 5")["status"] == run_eval.FAILED
    assert run_eval.grade(case, "")["status"] == run_eval.INCOMPLETE
    assert run_eval.grade(case, "<think>still thinking about 4")["status"] == run_eval.INCOMPLETE
    assert run_eval.grade(case, "working: 2 + 2 is", truncated=True)["status"] == run_eval.INCOMPLETE


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def test_shipped_cases_are_valid():
    cases, errors = run_eval.load_cases()
    assert errors == []
    assert run_eval.validate_cases(cases) == []
    assert len(cases) >= 60
    suites = {c["suite"] for c in cases}
    assert {"reasoning", "code", "security"} <= suites
    kinds = {c["kind"] for c in cases}
    assert set(run_eval.KINDS) <= kinds
    assert all(c.get("cwe") for c in cases if c["suite"] == "security")
    assert {c["difficulty"] for c in cases} == set(run_eval.DIFFICULTIES)
    assert any(c.get("smoke") for c in cases)


def test_validation_finds_problems():
    bad = [
        make_case(id="dup"), make_case(id="dup"),
        make_case(id="c1", kind="choice", choices=["x", "y"], answer="C"),
        make_case(id="f1", kind="fraction", answer="6/8"),
        make_case(id="l1", kind="lines", answer="9", code="a\nb"),
        make_case(id="a1", answer="4", aliases=["five"]),
        make_case(id="k1", kind="poem"),
        make_case(id="Bad Id"),
        make_case(id="s1", kind="lines", answer="1", code="a", cwe=["89"]),
    ]
    text = "\n".join(run_eval.validate_cases(bad))
    assert "duplicate id" in text
    assert "letter of one of its choices" in text
    assert "reduced (3/4)" in text
    assert "outside the code" in text
    assert "'five'" in text
    assert "kind must be one of" in text
    assert "lowercase identifier" in text
    assert "cwe must be a list" in text


def test_load_cases_reports_bad_json(tmp_path):
    (tmp_path / "a.jsonl").write_text(json.dumps(make_case()) + "\n{not json\n\n", encoding="utf-8")
    cases, errors = run_eval.load_cases(tmp_path)
    assert len(cases) == 1 and cases[0]["_where"] == "a.jsonl:1"
    assert len(errors) == 1 and "a.jsonl:2" in errors[0]


def test_select_cases():
    cases = [make_case(id="r1", suite="reasoning", smoke=True), make_case(id="r2", suite="reasoning"),
             make_case(id="s1", suite="security", smoke=True)]
    ids = lambda items: [c["id"] for c in items]          # noqa: E731
    assert ids(run_eval.select_cases(cases, "all")) == ["r1", "r2", "s1"]
    assert ids(run_eval.select_cases(cases, "smoke")) == ["r1", "s1"]
    assert ids(run_eval.select_cases(cases, "reasoning,smoke")) == ["r1"]
    assert ids(run_eval.select_cases(cases, "security,reasoning")) == ["r1", "r2", "s1"]
    assert ids(run_eval.select_cases(cases, "all", ["r*"])) == ["r1", "r2"]
    assert ids(run_eval.select_cases(cases, "all", ["s1,r2"])) == ["r2", "s1"]


def test_prompts_end_with_the_answer_format():
    cases, _ = run_eval.load_cases()
    for case in cases:
        prompt = run_eval.build_prompt(case)
        assert prompt.rstrip().splitlines()[-1].startswith("Answer: <"), case["id"]
    lines_case = next(c for c in cases if c["kind"] == "lines" and c.get("cwe"))
    prompt = run_eval.build_prompt(lines_case)
    assert "  1| " in prompt and "CWE: CWE-<number>" in prompt


def test_list_cases_and_validate_cli(capsys):
    assert run_eval.main(["--validate-cases"]) == 0
    assert "0 problem(s)" in capsys.readouterr().out
    assert run_eval.main(["--list-cases", "--case-id", "sec-001"]) == 0
    out = capsys.readouterr().out
    assert "sec-001" in out and "1 case(s)" in out


# --------------------------------------------------------------------------- #
# Think budget and runners (fake transports)
# --------------------------------------------------------------------------- #

def test_think_budget_soft_and_hard():
    budget = run_eval.ThinkBudget(max_tokens=1000, soft_reply=300, hard_reply=100)
    chars = run_eval.CHARS_PER_TOKEN
    assert budget.check("x" * 100 * chars) is None
    assert budget.check("x" * 750 * chars) is None                       # in the soft zone, not conclusive
    assert budget.check("x" * 750 * chars + " so the answer is 4") == "soft"
    assert budget.check("x" * 950 * chars) == "hard"


def _ollama_transport(requests_seen, thinking_tokens=2000):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        requests_seen.append((request.url.path, body))
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "thinking"]})
        if body.get("think"):
            chunks = [{"message": {"thinking": "hmm " * 10}, "done": False} for _ in range(thinking_tokens)]
        else:
            chunks = [{"message": {"content": "Answer: 4"}, "done": False},
                      {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 5}]
        return httpx.Response(200, text="\n".join(json.dumps(c) for c in chunks))
    return httpx.MockTransport(handler)


def test_ollama_runner_closes_long_reasoning():
    seen = []
    with httpx.Client(transport=_ollama_transport(seen)) as client:
        runner = run_eval.OllamaRunner(client, "http://ollama", "fake:1b", think="auto")
        budget = run_eval.ThinkBudget(max_tokens=600, soft_reply=200, hard_reply=100)
        out = runner.run(make_case(), "Q?", budget)
    assert out.think_close == "hard"
    assert out.output == "Answer: 4" and out.steps == 2
    chats = [body for path, body in seen if path == "/api/chat"]
    assert chats[0]["think"] is True and chats[0]["options"]["num_predict"] == 600
    assert chats[1]["think"] is False and chats[1]["options"]["num_predict"] == 100
    assert "Your reasoning so far" in chats[1]["messages"][1]["content"]
    assert run_eval.grade(make_case(), out.output)["passed"]


def test_ollama_runner_without_thinking_support():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        assert "think" not in json.loads(request.content)
        return httpx.Response(200, text=json.dumps({"message": {"content": "x"}, "done": True,
                                                    "done_reason": "length"}))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        out = run_eval.OllamaRunner(client, "http://ollama", "plain:1b").run(make_case(), "Q?", run_eval.ThinkBudget())
    assert out.truncated and out.think_close is None


def test_engine_runner_streams_and_denies_permissions():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        if request.url.path == "/api/conversations":
            return httpx.Response(200, json={"id": "c1"})
        if request.url.path == "/api/chat":
            events = [{"type": "message_start", "message_id": "m", "model": "fake"},
                      {"type": "permission_request", "request_id": "p1", "tool": "run_command"},
                      {"type": "token", "text": "It is 4.\n"}, {"type": "token", "text": "Answer: 4"},
                      {"type": "done"}]
            return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        runner = run_eval.EngineRunner(client, "http://engine", "auto", profile="precise")
        out = runner.run(make_case(), "Q?", run_eval.ThinkBudget())
    assert out.output.endswith("Answer: 4") and out.steps == 1
    chat_body = next(body for method, path, body in calls if path == "/api/chat")
    assert chat_body["computer_access"] is False and chat_body["full_access"] is False
    assert chat_body["profile"] == "precise"
    assert ("POST", "/api/permissions/p1", {"decision": "deny"}) in calls
    assert ("DELETE", "/api/conversations/c1", None) in calls


# --------------------------------------------------------------------------- #
# Trace and regrade
# --------------------------------------------------------------------------- #

def test_regrade_from_trace(tmp_path):
    cases = [make_case(id="a", answer="4"), make_case(id="b", kind="exact", answer="silent"),
             make_case(id="c", answer="7")]
    trace = tmp_path / "t.trace.jsonl"
    labels = {"mode": "raw", "model": "m", "profile": None, "think": False}
    records = [
        {"type": "header", "mode": "raw"},
        {"type": "case", "id": "a", **labels, "status": "FAILED", "got": "?", "output": "Answer: 4"},  # extractor fix
        {"type": "case", "id": "b", **labels, "status": "PASSED", "got": "silent", "output": "Answer: Silent."},
        {"type": "case", "id": "c", **labels, "status": "ERROR", "got": "?", "output": ""},
        {"type": "case", "id": "gone", **labels, "status": "PASSED", "got": "1", "output": "Answer: 1"},
    ]
    trace.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    report = run_eval.regrade_trace(trace, cases)
    assert [c["id"] for c in report["changed"]] == ["a"]
    assert report["changed"][0]["new_status"] == "PASSED"
    assert report["unknown"] == ["gone"] and report["not_graded"] == ["c"]
    summary = run_eval.summarize(report["results"])
    assert summary[0]["passed"] == 2 and summary[0]["errors"] == 1


def test_regrade_uses_the_last_attempt(tmp_path):
    cases = [make_case(id="a", answer="4")]
    labels = {"mode": "raw", "model": "m", "profile": None, "think": True}
    records = [{"type": "case", "id": "a", **labels, "status": "INCOMPLETE", "got": "?", "output": "", "attempt": 1},
               {"type": "case", "id": "a", **labels, "status": "PASSED", "got": "4", "output": "Answer: 4",
                "attempt": 2}]
    trace = tmp_path / "t.jsonl"
    trace.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    report = run_eval.regrade_trace(trace, cases)
    assert len(report["results"]) == 1 and report["results"][0]["passed"] and report["changed"] == []


def test_run_case_records_result_and_trace():
    class FakeRunner:
        def run(self, case, prompt, budget):
            assert budget.max_tokens == 8192                # retry doubles the budget
            return run_eval.RunOutput(output="Answer: 4", thinking="t", seconds=1.0, steps=1)

    args = run_eval.parse_args(["--tokens", "4096"])
    result, record = run_eval.run_case(FakeRunner(), make_case(), args, {"mode": "raw", "model": "m"}, retry=True)
    assert result["status"] == "PASSED" and result["attempt"] == 2 and result["model"] == "m"
    assert record["output"] == "Answer: 4" and record["prompt"].startswith("Q?")

    class Broken:
        def run(self, case, prompt, budget):
            raise httpx.ConnectError("down")

    result, _ = run_eval.run_case(Broken(), make_case(), args, {})
    assert result["status"] == "ERROR" and "ConnectError" in result["error"]


def test_budget_options_are_checked():
    with pytest.raises(SystemExit):
        run_eval.parse_args(["--tokens", "400", "--hard-limit-reply-budget", "512"])
    with pytest.raises(SystemExit):
        run_eval.parse_args(["--soft-limit-reply-budget", "100", "--hard-limit-reply-budget", "200"])


# --------------------------------------------------------------------------- #
# Speed gate of the coding benchmark
# --------------------------------------------------------------------------- #

def _row(task, passed, seconds, steps=5, run="20261005_100000", label="base", busy=False):
    return {"task": task, "passed": passed, "seconds": seconds, "steps": steps, "run": run, "label": label,
            "env": {"gpu_busy": busy}}


def test_compare_runs_verdicts():
    base = [_row("01", True, 1000), _row("02", True, 1000), _row("03", True, 1000), _row("04", False, 100),
            _row("05", True, 100), _row("06", True, 100)] + [_row("08", True, 1000)] * 3
    cur = [_row("01", True, 1040, busy=True), _row("02", True, 1070), _row("03", True, 1150), _row("04", True, 300),
           _row("05", False, 50), _row("07", True, 10)] + [_row("08", True, 1150)] * 3
    verdicts = {r["task"]: r for r in bench.compare_runs(base, cur)}
    assert verdicts["01"]["verdict"] == "ok" and "current gpu busy" in verdicts["01"]["notes"]
    assert verdicts["02"]["verdict"] == "investigate" and verdicts["02"]["delta_pct"] == 7.0
    # +15% on single runs: not enough repeats for a time regression; with 3 repeats on both sides it is one
    assert verdicts["03"]["verdict"] == "investigate" and "time: fewer than 3 repeats" in verdicts["03"]["notes"]
    assert verdicts["08"]["verdict"] == "regression"
    assert verdicts["04"]["verdict"] == "improved"
    assert verdicts["05"]["verdict"] == "regression" and "passed -> failed" in verdicts["05"]["notes"]
    assert verdicts["06"]["verdict"] == "missing" and verdicts["07"]["verdict"] == "new"
    assert bench.gate_exit_code(list(verdicts.values())) == 1
    table = bench.format_comparison(list(verdicts.values()), "base", "cur")
    assert "INVESTIGATE" in table and "REGRESSION" in table and "TOTAL" in table


def test_gate_passes_without_regressions():
    base = [_row("01", True, 100), _row("02", False, 100)]
    cur = [_row("01", True, 90), _row("02", False, 104)]
    comparison = bench.compare_runs(base, cur)
    assert {r["verdict"] for r in comparison} == {"faster", "ok"}
    assert bench.gate_exit_code(comparison) == 0


def test_latest_run_rows_and_compare_only_main(tmp_path, monkeypatch, capsys):
    rows = [_row("01", True, 100, run="20261001_090000", label="v1")] + \
        [_row("01", True, 200, run="20261002_090000", label="v1")] * 3 + \
        [_row("01", True, 230, run="20261003_090000", label="v2")] * 3       # 3 repeats: time is judged
    assert bench.latest_run_rows(rows, "v1")[0]["seconds"] == 200
    assert bench.latest_run_rows(rows)[0]["label"] == "v2"
    assert bench.latest_run_rows(rows, None, exclude_run="20261003_090000")[0]["seconds"] == 200
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(bench, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(bench, "TASKS_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--compare-only", "--baseline", "v1", "--label", "v2"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 1                                     # +15% = regression
    assert "REGRESSION" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--compare-only", "--baseline", "v1", "--label", "v2",
                                      "--regression-pct", "20"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 0                                     # now only "investigate"
    assert "INVESTIGATE" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["run_coding_bench.py", "--compare-only", "--baseline", "nope"])
    with pytest.raises(SystemExit) as exit_info:
        bench.main()
    assert exit_info.value.code == 2


# --------------------------------------------------------------------------- #
# Environment facts and busy-GPU warning (fake nvidia-smi)
# --------------------------------------------------------------------------- #

def _fake_nvidia_smi(tmp_path, apps: str) -> str:
    script = tmp_path / "nvidia-smi"
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        '  --query-gpu=*) echo "0, NVIDIA Test GPU, 8192, 1024, 97" ;;\n'
        f"  --query-compute-apps=*) printf '{apps}' ;;\n"
        "esac\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def test_busy_gpu_detected(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("coding_bench_env._process_command", lambda pid: "")       # fake pids: no real /proc lookup
    apps = ("101, /usr/bin/ollama, 4096\\n"
            "102, python3, 1900\\n"
            "103, /snap/chat-app/bin/chat, 10\\n")
    facts = bench.environment_facts(nvidia_smi=_fake_nvidia_smi(tmp_path, apps))
    assert facts["gpu_available"] and facts["gpu_free_mb"] == [1024]
    assert facts["gpus"][0]["name"] == "NVIDIA Test GPU" and facts["gpus"][0]["utilization_pct"] == 97
    assert [p["pid"] for p in facts["gpu_processes"]] == [101, 102, 103]
    assert [p["pid"] for p in facts["other_gpu_processes"]] == [102]   # Ollama expected, tiny app ignored
    assert facts["gpu_busy"] and facts["load_avg"] is not None
    assert bench.check_gpu_free(facts, allow_busy=False) is False
    assert "WARNING: 1 other GPU compute process" in capsys.readouterr().err
    assert bench.check_gpu_free(facts, allow_busy=True) is True
    assert "--allow-busy-gpu" in capsys.readouterr().err


def test_free_gpu_and_missing_nvidia_smi(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("coding_bench_env._process_command", lambda pid: "")
    facts = bench.environment_facts(nvidia_smi=_fake_nvidia_smi(tmp_path, "101, ollama, 4096\\n"))
    assert not facts["gpu_busy"] and bench.check_gpu_free(facts, allow_busy=False)
    assert capsys.readouterr().err == ""
    missing = bench.environment_facts(nvidia_smi=str(tmp_path / "does-not-exist"))
    assert missing["gpu_available"] is False and missing["gpu_busy"] is False
    assert bench.busy_gpu_warning(missing) == ""


def test_expected_process_list_is_configurable():
    snapshot = {"processes": [{"pid": 5, "name": "python3", "command": "python3 my_job.py", "used_memory_mb": 500}]}
    assert bench.other_gpu_processes(snapshot)
    assert bench.other_gpu_processes(snapshot, expected=("my_job",)) == []
    assert bench.other_gpu_processes(snapshot, min_mb=1000) == []
