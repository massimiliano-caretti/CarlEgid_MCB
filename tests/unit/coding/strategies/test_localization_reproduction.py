"""
Hierarchical fault localization (engine/coding/analysis/localization.py, tools/localization_tools.py) and reproduction tests
first (engine/coding/analysis/reproduction.py, agents/debug_mode.py hooks, arena / try_candidates scoring):

  - stack-trace frames -> project files / lines (Python, JS, Java, Go, pytest-style), failing test ids
  - ranking on a synthetic repo where the bug lives in a CALLEE of the named function (with and without the index)
  - skeleton size bounds; symbol and line picks with a fake model (and the deterministic fallback)
  - reproduction flow: fails before / passes after, non-reproducing test refined once, wrong failure, end note
  - arena scoring and try_candidates with a reproduction test
  - MULTI-TURN chat through the chat runner with a fake model: bug report -> localization note + card, reproduction
    test failing -> fix -> passing (evidence, task state, delivery report); the second turn continues the chat
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.modes import debug_mode as dm
from engine.coding.analysis import localization as L
from engine.coding.analysis import reproduction as R
from engine.tools.framework.base import Tool, ToolContext, ToolResult

MODEL = "m-loc"

REPO = {
    "app/__init__.py": "",
    "app/billing.py": ("from app.money import apply_discount\nfrom app.taxes import add_vat\n\n\n"
                       "def invoice_total(prices, discount=0.0):\n    \"\"\"Total of an invoice after the discount.\"\"\"\n"
                       "    subtotal = sum(prices)\n    return apply_discount(subtotal, discount)\n\n\n"
                       "def invoice_lines(prices):\n    return [add_vat(p) for p in prices]\n"),
    "app/money.py": ("def apply_discount(amount, rate):\n    \"\"\"Amount after a percentage discount.\"\"\"\n"
                     "    return round(amount * (1 - 2 * rate), 2)\n\n\n"
                     "def format_eur(amount):\n    return f\"{amount:.2f} EUR\"\n"),
    "app/taxes.py": "def add_vat(amount):\n    return amount * 1.22\n",
    "app/report.py": ("from app.billing import invoice_total\n\n\n"
                      "def monthly_report(orders):\n    return [invoice_total(o) for o in orders]\n"),
    "app/cli.py": "from app.report import monthly_report\n\n\ndef main():\n    print(monthly_report([[1, 2]]))\n",
    "app/users.py": "".join(f"def user_helper_{n}(user):\n    return user.total_{n}\n\n\n" for n in range(30)),
    "tests/__init__.py": "",
    "tests/test_billing.py": ("from app.billing import invoice_total\n\n\n"
                              "def test_no_discount():\n    assert invoice_total([100, 50]) == 150\n"),
}
BUG_REQUEST = ("invoice_total() returns the wrong amount when a discount is given:\n"
               "invoice_total([100, 50], discount=0.1) gives 120.0 instead of 135.0. Please fix the bug.")
REPRO_TEST = ("from app.billing import invoice_total\n\n\n"
              "def test_discount_applied_once():\n    assert invoice_total([100, 50], discount=0.1) == 135.0\n")


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def scan_facts(root: Path) -> L.ProjectFacts:
    return L.ProjectFacts(root, None)


# --------------------------------------------------------------------------- #
# Stack traces
# --------------------------------------------------------------------------- #

PY_TRACE = """Traceback (most recent call last):
  File "/home/ci/work/proj/app/report.py", line 5, in monthly_report
    return [invoice_total(o) for o in orders]
  File "/usr/lib/python3.12/functools.py", line 12, in wrapper
    return f()
  File "/home/ci/work/proj/app/billing.py", line 8, in invoice_total
    return apply_discount(subtotal, discount)
  File "/home/ci/work/proj/app/money.py", line 3, in apply_discount
    return round(amount * (1 - 2 * rate), 2)
ZeroDivisionError: division by zero
"""
JS_TRACE = """TypeError: Cannot read properties of undefined (reading 'total')
    at computeTotal (/home/u/proj/src/cart.js:12:15)
    at Object.<anonymous> (/home/u/proj/src/index.js:4:1)
    at Module._compile (node:internal/modules/cjs/loader:1256:14)
"""
JAVA_TRACE = """Exception in thread "main" java.lang.NullPointerException
\tat com.acme.shop.Cart.total(Cart.java:42)
\tat com.acme.shop.Main.main(Main.java:10)
"""
GO_TRACE = """panic: runtime error: index out of range [3] with length 3

goroutine 1 [running]:
main.(*Server).handle(...)
\t/home/u/proj/server/handler.go:27 +0x1d
main.main()
\t/home/u/proj/main.go:9 +0x25
"""
FILES = ["app/report.py", "app/billing.py", "app/money.py", "src/cart.js", "src/index.js",
         "src/main/java/com/acme/shop/Cart.java", "src/main/java/com/acme/shop/Main.java", "server/handler.go", "main.go",
         "tests/test_cart.py", "lib/money.py"]


def mapped(text: str, root: Path) -> list[tuple[str, int, str, int]]:
    frames = L.parse_stack_frames(text)
    out = []
    for frame in frames:
        frame.path = L.map_to_repo(frame.file, root, FILES)
        if frame.path:
            out.append((frame.path, frame.line, frame.function, frame.rank))
    return sorted(out, key=lambda f: f[3])


def test_python_frames_are_mapped_innermost_first(tmp_path):
    frames = mapped(PY_TRACE, tmp_path)
    assert frames[0][:3] == ("app/money.py", 3, "apply_discount")
    assert [f[0] for f in frames] == ["app/money.py", "app/billing.py", "app/report.py"]   # stdlib frame dropped
    # a relative path / a path inside the project root map directly; an unknown namesake does not
    assert L.map_to_repo(str(tmp_path / "app/money.py"), tmp_path, FILES) == "app/money.py"
    assert L.map_to_repo("money.py", tmp_path, FILES) == ""                 # two files named money.py: ambiguous
    assert L.map_to_repo("/opt/other/x/money.py", tmp_path, FILES) == ""


def test_js_java_go_and_pytest_frames(tmp_path):
    assert mapped(JS_TRACE, tmp_path)[:2] == [("src/cart.js", 12, "computeTotal", 0), ("src/index.js", 4, "", 1)]
    java = mapped(JAVA_TRACE, tmp_path)
    assert java[0] == ("src/main/java/com/acme/shop/Cart.java", 42, "Cart.total", 0)
    assert java[1][0] == "src/main/java/com/acme/shop/Main.java"
    go = mapped(GO_TRACE, tmp_path)
    assert go[0][:3] == ("server/handler.go", 27, "main.(*Server).handle") and go[1][:2] == ("main.go", 9)
    pytest_out = "tests/test_cart.py:12: AssertionError\nFAILED tests/test_cart.py::test_total - assert 1 == 2"
    assert mapped(pytest_out, tmp_path)[0][:2] == ("tests/test_cart.py", 12)
    ids = L.failing_test_ids(pytest_out + "\n--- FAIL: TestHandle (0.00s)\nFAIL: test_y (pkg.tests.TestC)\n"
                             " FAIL  src/cart.test.js\ntest cart::totals ... FAILED")
    assert ids == ["tests/test_cart.py::test_total", "cart::totals", "pkg.tests.TestC.test_y", "TestHandle",
                   "src/cart.test.js"]


# --------------------------------------------------------------------------- #
# Ranking
# --------------------------------------------------------------------------- #

def test_bug_in_a_callee_is_in_the_top_three_without_an_index(tmp_path):
    root = write(tmp_path / "proj", REPO)
    result = L.rank_files(root, BUG_REQUEST, scan_facts(root))
    top = [c.path for c in result.files[:3]]
    assert "app/money.py" in top and top[0] == "app/billing.py"
    money = next(c for c in result.files if c.path == "app/money.py")
    assert any("called by invoice_total" in reason for reason in money.reasons)
    assert "tests/test_billing.py" not in [c.path for c in result.files]     # tests are listed apart
    assert "scan" in result.sources and "mentions" in result.sources


def test_bug_in_a_callee_is_in_the_top_three_with_the_index(tmp_path, monkeypatch):
    from engine.coding import repo_index

    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "index-db"))
    root = write(tmp_path / "proj", REPO)
    index = repo_index.get_index(root)
    try:
        assert index.refresh()["complete"]
        result = L.rank_files(root, BUG_REQUEST, L.ProjectFacts(root, index))
        top = [c.path for c in result.files[:3]]
        assert "app/money.py" in top and "index" in result.sources
        assert "tests/test_billing.py" in result.tests
    finally:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def test_stack_trace_wins_over_names(tmp_path):
    root = write(tmp_path / "proj", REPO)
    trace = PY_TRACE.replace("/home/ci/work/proj", str(root))
    result = L.rank_files(root, "monthly_report crashes:\n" + trace, scan_facts(root))
    assert result.files[0].path == "app/money.py" and 3 in result.files[0].lines
    assert result.frames and result.frames[0].path


# --------------------------------------------------------------------------- #
# Skeletons, model picks, pipeline
# --------------------------------------------------------------------------- #

def test_skeleton_is_compact_and_bounded(tmp_path):
    big = "".join(f"def function_number_{n}(alpha, beta, gamma=None):\n    \"\"\"Doc line {n} explaining things.\"\"\"\n"
                  f"    return alpha\n\n\n" for n in range(400))
    root = write(tmp_path / "proj", {**REPO, "app/big.py": big})
    facts = scan_facts(root)
    text = L.skeleton(facts, "app/money.py")
    assert "L1-3 def apply_discount(amount, rate) - Amount after a percentage discount." in text
    assert "return round" not in text                                      # signatures only, no bodies
    bounded = L.skeleton(facts, "app/big.py", max_chars=900)
    assert len(bounded) <= 900 and "more symbols" in bounded
    many = L.skeletons(facts, ["app/big.py", "app/money.py", "app/billing.py", "app/users.py", "app/cli.py"],
                       total_chars=2000)
    assert len(many) <= 2100


def scripted_ask(answers: dict[str, str], seen: list[str]):
    async def ask(request: str, max_tokens: int) -> str:
        seen.append(request)
        for key, answer in answers.items():
            if key in request:
                return answer
        return ""
    return ask


def test_model_picks_symbols_then_lines(tmp_path):
    root = write(tmp_path / "proj", REPO)
    seen: list[str] = []
    ask = scripted_ask({
        "step 1/2": "1. app/money.py::apply_discount - applies the rate twice\napp/billing.py::invoice_total - caller\n"
                    "app/nowhere.py::ghost - invented",
        "step 2/2": "app/money.py:3-3 - the rate is doubled\napp/billing.py:7-8 - passes the discount",
    }, seen)
    result = asyncio.run(L.localize(root, BUG_REQUEST, ask=ask, facts=scan_facts(root)))
    assert [s.name for s in result.symbols] == ["apply_discount", "invoice_total"]
    assert result.ranges[0].where() == "app/money.py:3" and result.ranges[0].source == "model"
    assert "rate is doubled" in result.ranges[0].reason and "applies the rate twice" in result.ranges[0].reason
    assert "### app/money.py" in seen[0] and "    3 |     return round" in seen[1]        # skeleton, numbered bodies
    note = result.note()
    assert note.startswith(L.NOTE_TITLE) and "1. app/money.py:3 (apply_discount)" in note and len(note) <= L.NOTE_MAX_CHARS
    card = result.card()
    assert card["kind"] == "localization" and card["items"][0]["path"] == "app/money.py" and "path" not in card


def test_unusable_model_answers_fall_back_to_deterministic_picks(tmp_path):
    root = write(tmp_path / "proj", REPO)
    ask = scripted_ask({"step 1/2": "I think the problem is somewhere in the billing code."}, [])
    result = asyncio.run(L.localize(root, BUG_REQUEST, ask=ask, facts=scan_facts(root)))
    names = [s.name for s in result.symbols]
    assert "invoice_total" in names and "apply_discount" in names and "model" not in result.sources
    assert {r.path for r in result.ranges} >= {"app/billing.py", "app/money.py"}
    # no model at all, and a slow model: bounded, still deterministic
    plain = asyncio.run(L.localize(root, BUG_REQUEST, facts=scan_facts(root)))
    assert plain.ranges and plain.elapsed_s < 30

    async def slow(request, tokens):
        await asyncio.sleep(10)
        return "app/money.py::apply_discount - x"
    bounded = asyncio.run(L.localize(root, BUG_REQUEST, ask=slow, facts=scan_facts(root), max_s=1.5))
    assert bounded.ranges and bounded.elapsed_s < 5


def test_localize_tool_and_policy(services, tmp_path):
    from engine.tools.code.localize import LocalizeTool

    root = write(tmp_path / "proj", REPO)
    seen: list[str] = []

    async def chat(model, messages, **kwargs):
        seen.append(messages[-1]["content"])
        return {"content": "app/money.py::apply_discount - doubled rate" if "step 1/2" in messages[-1]["content"] else
                "app/money.py:3-3 - doubled rate"}
    services.ollama.chat = chat

    async def emit(event):
        pass
    context = ToolContext(conversation_id="chat-loc-tool", model_name=MODEL, services=services, emit=emit, project_root=root)
    result = asyncio.run(LocalizeTool().run({"question": BUG_REQUEST}, context))
    assert result.ok and "app/money.py:3 (apply_discount)" in result.output and result.cards[0]["kind"] == "localization"
    assert seen and seen[0].startswith("Task to localize:")
    again = asyncio.run(LocalizeTool().run({"question": ""}, context))
    assert again.output == result.output                                       # the latest localization of the chat
    assert services.tools.get("localize") is not None and services.settings.agent.permissions["localize"] == "auto"


# --------------------------------------------------------------------------- #
# Reproduction flow (real debug protocol, fake loop)
# --------------------------------------------------------------------------- #

def repro_loop(services, root: Path, request: str):
    async def emit(event):
        pass
    context = ToolContext(conversation_id="chat-repro", model_name=MODEL, services=services, emit=emit, project_root=root)
    from engine.coding.verification.evidence import EvidenceLog
    loop = SimpleNamespace(_ctx=context, _services=services, notes=[], localization=None, task_recorder=None,
                           verification=SimpleNamespace(evidence=EvidenceLog(), generation=0, changed=[]))
    loop.add_note = loop.notes.append
    session = dm.DebugSession(dm.DebugProtocol(), "chat-repro")
    session.scratch_roots = (Path(context.workspace).resolve(),)
    session.protocol.activate(request)
    loop.debug = session
    return loop


def call(name, **arguments):
    return {"id": name, "name": name, "arguments": arguments}


def write_test(loop, root: Path, relative: str, content: str):
    (root / relative).parent.mkdir(parents=True, exist_ok=True)
    (root / relative).write_text(content, encoding="utf-8")
    dm.observe(loop, call("write_file", path=relative, content=content), ToolResult("written"))


FAIL_OUTPUT = ("0 passed, 1 failed, 0 errors\nFAILED tests/test_repro_billing.py::test_discount_applied_once\n"
               "AssertionError: assert 120.0 == 135.0")
PASS_OUTPUT = "1 passed, 0 failed, 0 errors"


def test_reproduction_fails_before_and_passes_after_the_fix(services, tmp_path):
    root = write(tmp_path / "proj", REPO)
    loop = repro_loop(services, root, BUG_REQUEST)
    test = R.request_first(loop, BUG_REQUEST)
    assert test is not None and loop.notes[-1].startswith("[Reproduction test first]")
    assert "tests/test_repro_" in loop.notes[-1] and "(pytest)" in loop.notes[-1]
    # the test goes in the PROJECT's tests folder: outputs/ and the chat workspace are invisible to the verification
    assert "Save it inside the project, in the tests/ folder: not in outputs/" in loop.notes[-1]
    write_test(loop, root, "tests/test_repro_billing.py", REPRO_TEST)
    assert test.status == R.WRITTEN and test.tests == ["test_discount_applied_once"]
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"), ToolResult(FAIL_OUTPUT, ok=False))
    assert test.status == R.CONFIRMED and "assertion" in test.reason
    assert any(n.startswith("[Reproduction confirmed]") for n in loop.notes)
    assert loop.debug.protocol.stage == dm.HYPOTHESIZE                        # the protocol took it as the reproduction
    # turn end without running it again after the fix: one note
    (root / "app/money.py").write_text(REPO["app/money.py"].replace("2 * rate", "rate"), encoding="utf-8")
    dm.observe(loop, call("edit_file", path="app/money.py", old_text="2 * rate", new_text="rate"), ToolResult("edited"))
    assert R.end_note(loop.debug).startswith("[Reproduction test not run after the fix]")
    assert R.end_note(loop.debug) is None                                       # once
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"), ToolResult(PASS_OUTPUT, ok=True))
    assert test.status == R.PASSING and test.after_ok is True and loop.debug.protocol.verified
    sources = [(r.source, r.ok) for r in loop.verification.evidence.records]
    assert sources == [("reproduction", False), ("reproduction", True)]
    state = loop.debug.protocol.to_state()
    assert state["reproduction_test"]["status"] == "passing"
    restored = dm.DebugProtocol()
    restored.restore(json.loads(json.dumps(state)))                            # resume after an interruption
    assert restored.repro.status == "passing" and restored.repro.path == "tests/test_repro_billing.py"
    assert "passes after it" in test.summary()


def test_non_reproducing_test_is_refined_once(services, tmp_path):
    root = write(tmp_path / "proj", REPO)
    loop = repro_loop(services, root, BUG_REQUEST)
    test = R.request_first(loop, BUG_REQUEST)
    write_test(loop, root, "tests/test_repro_billing.py", REPRO_TEST.replace("discount=0.1) == 135.0", ") == 150"))
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"), ToolResult(PASS_OUTPUT, ok=True))
    assert test.status == R.NOT_REPRODUCING and test.refinements == 1
    assert loop.notes[-1].startswith("[Reproduction test does not reproduce]")
    assert loop.debug.protocol.stage == dm.REPRODUCE
    # refined, still passing: no more refinements, the turn goes on
    write_test(loop, root, "tests/test_repro_billing.py", REPRO_TEST.replace("discount=0.1) == 135.0", "[1]) == 1"))
    assert test.status == R.WRITTEN
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"), ToolResult(PASS_OUTPUT, ok=True))
    assert test.status == R.UNCONFIRMED and loop.notes[-1].startswith("[Reproduction not confirmed]")
    assert R.current_test(SimpleNamespace(services=services, conversation_id="x")) is None


def test_failure_for_another_reason_is_not_a_reproduction(services, tmp_path):
    root = write(tmp_path / "proj", REPO)
    loop = repro_loop(services, root, BUG_REQUEST)
    test = R.request_first(loop, BUG_REQUEST)
    write_test(loop, root, "tests/test_repro_billing.py", "from app.bill import invoice_total\n" + REPRO_TEST)
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"),
               ToolResult("ERROR collecting tests/test_repro_billing.py\nModuleNotFoundError: No module named 'app.bill'",
                          ok=False))
    assert test.status == R.WRONG_FAILURE and "setup error" in test.reason
    assert loop.debug.protocol.stage == dm.REPRODUCE                            # not taken as the reproduction
    write_test(loop, root, "tests/test_repro_billing.py", REPRO_TEST)
    dm.observe(loop, call("run_tests", target="tests/test_repro_billing.py"), ToolResult(FAIL_OUTPUT, ok=False))
    assert test.status == R.CONFIRMED and loop.debug.protocol.stage == dm.HYPOTHESIZE
    # failure relation rules
    assert R.failure_relates("ZeroDivisionError: division by zero", "it raises ZeroDivisionError")[0]
    assert not R.failure_relates("KeyError: 'x'", "it raises ZeroDivisionError")[0]
    assert R.failure_relates("Traceback ...\n  in apply_discount\nTypeError: bad", "wrong total", ["apply_discount"])[0]


def test_scratch_reproduction_when_no_test_files_are_wanted(services, tmp_path):
    root = write(tmp_path / "proj", REPO)
    request = BUG_REQUEST + " Do not add new test files to the project."
    loop = repro_loop(services, root, request)
    test = R.request_first(loop, request)
    scratch = Path(loop._ctx.workspace) / "scratch"
    # The note names the scratch folder by its place (the working folder of the Environment section), never by an
    # absolute path inside CarlEgid's data folder; the suggested path is the bare file name
    assert test.scratch and "scratch folder of this chat" in loop.notes[-1] and "e.g. test_repro_bug.py," in loop.notes[-1]
    assert str(scratch) not in loop.notes[-1] and scratch.is_dir()
    target = scratch / "test_repro_money.py"
    target.write_text(REPRO_TEST, encoding="utf-8")
    dm.observe(loop, call("write_file", path=str(target), content=REPRO_TEST), ToolResult("written"))
    assert test.path == str(target.resolve()) or test.absolute == str(target.resolve())
    dm.observe(loop, call("run_tests", target=str(target)), ToolResult(FAIL_OUTPUT, ok=False))
    assert test.status == R.CONFIRMED and test.scratch
    copy = tmp_path / "copy"
    copy.mkdir()
    relative = R.materialize(test, copy, root)
    assert relative == "test_repro_money.py" and (copy / relative).read_text() == REPRO_TEST


# --------------------------------------------------------------------------- #
# Arena / try_candidates
# --------------------------------------------------------------------------- #

def test_arena_scoring_includes_the_reproduction_test():
    from engine.coding.strategies.arena import ArenaRecord, AttemptResult, score_attempt

    passing = AttemptResult(1, status="done", tests_ran=True, tests_passed=1, tests_failed=1, judge_rating=4,
                            diff_lines=60, changes=[{}], repro_ran=True, repro_passed=True)
    failing = AttemptResult(2, status="done", tests_ran=True, tests_passed=5, judge_rating=10, diff_lines=5,
                            changes=[{}], repro_ran=True, repro_passed=False)
    plain = AttemptResult(3, status="done", tests_ran=True, tests_passed=5, judge_rating=10, diff_lines=5, changes=[{}])
    for attempt in (passing, failing, plain):
        attempt.score = score_attempt(attempt, True)
    assert score_attempt(failing, True) < 0.5 * score_attempt(plain, True)
    # the passing attempt's failed test was already failing before (a pre-existing failure, not a regression)
    record = ArenaRecord("a" * 12, "chat", "/tmp/p", "fix", attempts=[failing, passing], status="ready",
                         baseline_tests={"passed": 1, "failed": 1, "errors": 0})
    assert [a.number for a in record.ranking()] == [1, 2]                     # must pass, whatever the score
    public = record.public()
    assert public["best_attempt"] == 1 and public["attempts"][0]["number"] == 1 and public["attempts"][0]["repro_ran"]
    # old records without the new fields still load
    old = record.to_json()
    for attempt in old["attempts"]:
        for key in ("repro_ran", "repro_passed", "repro_test"):
            attempt.pop(key)
    assert ArenaRecord.from_json(old).attempts[0].repro_ran is False


def confirmed_session(services, conversation_id: str, root: Path) -> R.ReproductionTest:
    session = dm.DebugSession(dm.DebugProtocol(), conversation_id)
    session.protocol.activate("bug")
    test = R.ReproductionTest(status=R.CONFIRMED, path="tests/test_repro_billing.py",
                              absolute=str((root / "tests/test_repro_billing.py").resolve()), content=REPRO_TEST,
                              tests=["test_discount_applied_once"])
    session.protocol.repro = test
    dm._registry(services)[conversation_id] = session
    return test


def test_arena_attempt_runs_the_reproduction_test_in_its_copy(services, tmp_path, monkeypatch):
    from engine.agents.specialists import arena_runner
    from engine.coding.strategies.arena import ArenaRecord, AttemptResult

    root = write(tmp_path / "proj", REPO)
    confirmed_session(services, "chat-arena", root)
    copy = write(tmp_path / "attempt", {**REPO, "app/money.py": REPO["app/money.py"].replace("2 * rate", "rate")})
    runs = []

    async def fake_tests(context, where, command, target):
        runs.append((where, target))
        fixed = "2 * rate" not in (where / "app/money.py").read_text()
        name = "tests/test_repro_billing.py::test_discount_applied_once"         # the run names its tests (CRIT-5)
        return {"passed": 1 if fixed else 0, "failed": 0 if fixed else 1, "errors": 0, "output": "",
                "passed_names": [name] if fixed else [], "failing_names": [] if fixed else [name]}
    monkeypatch.setattr(arena_runner.scoring, "run_worktree_tests", fake_tests)

    async def emit(event):
        pass
    context = ToolContext(conversation_id="chat-arena", model_name=MODEL, services=services, emit=emit, project_root=root)
    record = ArenaRecord("b" * 12, "chat-arena", str(root), "fix the discount")
    attempt = AttemptResult(1, changes=[{}])
    asyncio.run(arena_runner.score_reproduction(context, context, copy, record, attempt))
    assert runs == [(copy, "tests/test_repro_billing.py")] and (copy / "tests/test_repro_billing.py").read_text() == REPRO_TEST
    assert attempt.repro_ran and attempt.repro_passed and "PASSES" in arena_runner.describe_attempt(attempt, 0)


def test_try_candidates_requires_the_reproduction_test_to_pass(services, tmp_path, monkeypatch):
    from engine.tools.code import candidates as candidate_tools

    root = write(tmp_path / "proj", REPO)
    confirmed_session(services, "chat-cand", root)
    target = root / "app/money.py"
    candidates = [REPO["app/money.py"].replace("2 * rate", "3 * rate"),          # suite passes, reproduction fails
                  REPO["app/money.py"].replace("2 * rate", "rate")]              # both pass

    async def chat(model, messages, **kwargs):
        return {"content": f"```python\n{candidates.pop(0)}```"}
    services.ollama.chat = chat

    class FakeRunner:
        async def run(self, arguments, context):
            text = target.read_text()
            if "test_repro" in str(arguments.get("target") or ""):
                ok = "(1 - rate)" in text
                return ToolResult(PASS_OUTPUT if ok else FAIL_OUTPUT, ok=ok)
            return ToolResult(PASS_OUTPUT, ok=True)
    monkeypatch.setattr(candidate_tools, "RunTestsTool", FakeRunner)

    async def emit(event):
        pass
    context = ToolContext(conversation_id="chat-cand", model_name=MODEL, services=services, emit=emit, project_root=root)
    services.file_reads.record("chat-cand", target, target.read_bytes())
    result = asyncio.run(candidate_tools.TryCandidatesTool().run(
        {"path": "app/money.py", "instructions": "fix the discount", "candidates": 2}, context))
    assert "Attempt 1: 1 passed, 0 failed, 0 errors, reproduction test FAILS" in result.output
    assert "Applied attempt 2" in result.output and "(1 - rate)" in target.read_text()


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

class FakeRunTests(Tool):
    """Stands in for run_tests: the reproduction test fails while apply_discount doubles the rate."""
    name = "run_tests"
    group = "code"
    input_schema = {"type": "object", "properties": {"target": {"type": "string"}}, "required": []}

    def __init__(self, project: Path):
        self.project = project
        self.targets: list[str] = []

    async def run(self, arguments, context):
        self.targets.append(str(arguments.get("target") or ""))
        if "2 * rate" in (self.project / "app/money.py").read_text():
            return ToolResult(FAIL_OUTPUT, ok=False)
        return ToolResult(PASS_OUTPUT, ok=True)


class ScriptedModel:
    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []
        self.side_questions: list[str] = []
        self.side_requests: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: the discount is computed in the money helpers."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        last = str(messages[-1]["content"]) if messages else ""
        self.side_questions.append(last)
        self.side_requests.append(json.loads(json.dumps(messages)))
        if "[Fault localization, step 1/2" in last:
            return {"content": "app/money.py::apply_discount - the rate may be applied twice\n"
                               "app/billing.py::invoice_total - passes the discount"}
        if "[Fault localization, step 2/2" in last:
            return {"content": "app/money.py:3-3 - multiplies the rate by 2"}
        return {"content": ""}


def tool_call(name, arguments, content=""):
    return {"message": {"content": content, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


def test_multi_turn_bug_fix_with_localization_and_reproduction(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo

    project = write(tmp_path / "billing_project", REPO)
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    fake = ScriptedModel()
    run_tests = FakeRunTests(project)
    tools = [services.tools.get("read_file"), services.tools.get("write_file"), services.tools.get("edit_file"), run_tests]

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    for name in ("write_file", "edit_file", "read_file"):
        services.permissions.set_policy(name, "auto")
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))
    second = "Thanks! In one sentence, what was wrong in the code you changed?"

    async def scenario():
        fake.scripts = [
            tool_call("write_file", {"path": "tests/test_repro_billing.py", "content": REPRO_TEST}),
            tool_call("run_tests", {"target": "tests/test_repro_billing.py"}),
            tool_call("read_file", {"path": "app/money.py"},
                      content="Hypotheses:\n1. apply_discount doubles the discount rate\n2. invoice_total passes a wrong rate"),
            tool_call("edit_file", {"path": "app/money.py", "old_text": "(1 - 2 * rate)", "new_text": "(1 - rate)"}),
            tool_call("run_tests", {"target": "tests/test_repro_billing.py"}),
            {"message": {"content": "Fixed: apply_discount applied the discount twice; the reproduction test passes."},
             "done": True},
        ]
        events1 = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message=BUG_REQUEST, model=MODEL, language="en", verification="light"))]
        first_session = getattr(services, dm.REGISTRY_ATTRIBUTE)[conversation_id]
        calls_before = len(fake.calls)
        fake.scripts = [{"message": {"content": "apply_discount multiplied the rate by two."}, "done": True}]
        events2 = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message=second, model=MODEL, language="en", verification="light"))]
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, first_session, calls_before

    events1, events2, first_session, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    assert "(1 - rate)" in (project / "app/money.py").read_text()

    # Turn 1: localization (two side questions: symbols, then lines), note appended, card shown and saved
    assert any("[Fault localization, step 1/2" in q and "### app/money.py" in q for q in fake.side_questions)
    assert any("[Fault localization, step 2/2" in q and "|     return round" in q for q in fake.side_questions)
    sent = [str(m.get("content")) for messages in fake.calls[:calls_before] for m in messages]
    note = next(text for text in sent if text.startswith(L.NOTE_TITLE))
    assert "1. app/money.py:3 (apply_discount) - multiplies the rate by 2" in note
    assert any(text.startswith("[Reproduction test first]") for text in sent)
    assert any(text.startswith("[Reproduction confirmed]") for text in sent)
    # Prefix-cache contract: the side questions extend the turn's prefix, every step extends the previous one
    steps = [m for m in fake.calls[:calls_before] if str(m[0].get("content")).startswith("You are CarlEgid")
             and not str(m[-1].get("content")).startswith("[Before using the tools]")]
    assert len(steps) >= 6
    assert all(steps[k][:len(steps[k - 1])] == steps[k - 1] for k in range(1, len(steps)))
    localization_side = [r for r in fake.side_requests if "[Fault localization" in str(r[-1]["content"])]
    assert len(localization_side) == 2
    assert all(steps[0][:len(r) - 1] == r[:-1] for r in localization_side)
    live_cards = [e["file"] for e in events1 if e["type"] == "attachment" and e["file"].get("kind") == "localization"]
    assert live_cards and live_cards[0]["items"][0]["path"] == "app/money.py"
    stored = services.conversations.list_messages(conversation_id)
    saved_cards = [a for m in stored for a in (m.get("attachments") or []) if a.get("kind") == "localization"]
    assert len(saved_cards) == 1 and saved_cards[0]["id"] == live_cards[0]["id"]

    # Reproduction: failed before the fix, passed after; in the turn state, the evidence and the delivery report
    test = first_session.protocol.repro
    assert test.status == R.PASSING and test.path == "tests/test_repro_billing.py" and test.before_ok is False
    assert run_tests.targets[:2] == ["tests/test_repro_billing.py", "tests/test_repro_billing.py"]
    run = runner.task_store.runs(conversation_id)[0]
    state = runner.task_store.state(run["id"])
    assert state["reproduction"]["status"] == "passing"
    assert state["debug"]["reproduction_test"]["status"] == "passing" and state["localization"]["ranges"]
    reports = [a for m in stored for a in (m.get("attachments") or []) if a.get("kind") == "delivery_report"]
    assert reports
    report = reports[0]
    assert [r["ok"] for r in report["tests"]["runs"] if r["source"] == "reproduction"] == [False, True]
    assert any("Reproduction test tests/test_repro_billing.py: failed before the fix" in d["text"]
               for d in report["decisions"])

    # Turn 2 continues: it sees turn 1 (request, saved card, tool results) and answers
    turn2 = fake.calls[calls_before:]
    assert turn2
    user_texts = [str(m["content"]) for m in turn2[-1] if m["role"] == "user"]
    assert any(BUG_REQUEST in t for t in user_texts) and any(second in t for t in user_texts)
    final = services.conversations.list_messages(conversation_id)[-1]
    assert final["role"] == "assistant" and "multiplied the rate" in final["content"]
