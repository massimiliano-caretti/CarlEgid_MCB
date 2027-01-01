"""
Ranking signals of coding turns: personalized PageRank over the repository index (repo map), spectrum-based fault
localization (Ochiai) and the goal + plan recitation cadence of long turns.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.coding import repo_index


@pytest.fixture()
def index_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    roots: list[Path] = []
    yield roots
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --------------------------------------------------------------------------- #
# Personalized PageRank
# --------------------------------------------------------------------------- #

def graph_of(edges: list[tuple[int, int, float]], size: int):
    from engine.coding.repo_index.pagerank import FileGraph

    sources = np.array([e[0] for e in edges], dtype=np.int64)
    targets = np.array([e[1] for e in edges], dtype=np.int64)
    raw = np.array([e[2] for e in edges], dtype=np.float64)
    out = np.bincount(sources, weights=raw, minlength=size)
    return FileGraph((), np.arange(size), [f"f{i}.py" for i in range(size)], {i: i for i in range(size)},
                     sources, targets, raw / out[sources], out == 0)


def test_pagerank_matches_the_closed_form_and_personalization_moves_mass():
    from engine.coding.repo_index.pagerank import personalized_pagerank

    # 0 -> 1 -> 2 -> 0 plus 3 -> 2: node 2 collects the most rank
    graph = graph_of([(0, 1, 1.0), (1, 2, 1.0), (2, 0, 1.0), (3, 2, 1.0)], 4)
    rank = personalized_pagerank(graph, tolerance=1e-12, max_iterations=500)
    size, damping = 4, 0.85
    transition = np.zeros((size, size))
    for s, t, w in zip(graph.sources, graph.targets, graph.weights):
        transition[t, s] += w
    exact = np.linalg.solve(np.eye(size) - damping * transition, (1 - damping) / size * np.ones(size))
    assert np.allclose(rank, exact / exact.sum(), atol=1e-8)
    assert rank.argmax() == 2 and abs(rank.sum() - 1) < 1e-9
    focused = personalized_pagerank(graph, {3: 1.0})
    assert focused[3] > rank[3] * 3                        # the focus file gains mass
    # dangling nodes keep the total mass; an empty graph is fine
    dangling = personalized_pagerank(graph_of([(0, 1, 1.0)], 3))
    assert abs(dangling.sum() - 1) < 1e-9 and dangling[1] > dangling[2]


def test_pagerank_is_fast_on_a_large_sparse_graph():
    from engine.coding.repo_index.pagerank import personalized_pagerank

    rng = np.random.default_rng(1)
    size, edges = 50_000, 300_000
    sources = rng.integers(0, size, edges)
    targets = (rng.zipf(1.6, edges) - 1) % size              # a few hub files, a long tail
    keep = sources != targets
    graph = graph_of(list(zip(sources[keep].tolist(), targets[keep].tolist(), [1.0] * int(keep.sum()))), size)
    started = time.perf_counter()
    rank = personalized_pagerank(graph, {5: 1.0, 7: 1.0})
    assert time.perf_counter() - started < 3.0
    assert rank.argmax() == 0 and abs(rank.sum() - 1) < 1e-6


SHOP = {
    "shop/__init__.py": "",
    "shop/money.py": "def cents(value):\n    return round(value * 100)\n\n\ndef euros(value):\n    return value / 100\n",
    "shop/tax.py": "from .money import cents\n\n\ndef vat(amount):\n    return cents(amount) * 22 // 100\n",
    "shop/cart.py": ("from .money import cents\nfrom .tax import vat\n\n\nclass Cart:\n    def __init__(self):\n"
                     "        self.items = []\n\n    def total(self):\n        return sum(cents(i) for i in self.items)\n\n"
                     "    def with_vat(self):\n        return self.total() + vat(self.total())\n"),
    "shop/shipping.py": "from .money import euros\n\n\ndef shipping_cost(weight):\n    return euros(weight * 50)\n",
    "shop/report.py": "from .cart import Cart\n\n\ndef report(cart):\n    return str(cart.total())\n",
    "tools/lint.py": "def lint(path):\n    return []\n",
    "tools/format.py": "def format_code(text):\n    return text.strip()\n",
}


def test_file_ranks_are_personalized_and_cached_per_index_version(tmp_path, index_roots):
    from engine.coding.repo_index import pagerank

    root = write(tmp_path / "proj", SHOP)
    index_roots.append(root)
    index = repo_index.get_index(root)
    assert index.refresh()["complete"]
    pagerank.clear_cache()
    plain, symbols = pagerank.file_ranks(index)
    assert max(plain, key=plain.get) == "shop/money.py"                # used by everything
    assert plain["shop/money.py"] > plain["tools/lint.py"]
    focused, _ = pagerank.file_ranks(index, "the shipping cost is wrong", focus_files=["shop/shipping.py"])
    assert focused["shop/shipping.py"] > plain["shop/shipping.py"]
    assert focused["shop/shipping.py"] > focused["shop/report.py"]
    # symbol scores: cents is referenced the most
    names = {row["id"]: row["name"] for row in index.query("SELECT id, name FROM symbols")}
    assert names[max(symbols, key=symbols.get)] == "cents"
    # cached per version; an edit changes the version and the graph
    version = pagerank.graph_version(index)
    assert pagerank.graph_for(index) is pagerank.graph_for(index)
    write(root, {"tools/lint.py": "from shop.money import cents\n\n\ndef lint(path):\n    return [cents(1)]\n"})
    index.update_paths([root / "tools/lint.py"])
    assert pagerank.graph_version(index) != version


def test_repo_map_uses_pagerank_and_turn_focus(tmp_path, index_roots):
    from engine.coding.analysis.code_map import repo_map, turn_focus_files

    files = dict(SHOP)
    for number in range(30):                                  # many unrelated files compete for the map budget
        files[f"misc/module_{number}.py"] = f"def helper_{number}():\n    return {number}\n"
    root = write(tmp_path / "proj", files)
    index_roots.append(root)
    assert repo_index.get_index(root).refresh()["complete"]
    plain = repo_map(root, "", budget_chars=400)
    assert "shop/money.py" in plain
    focused = repo_map(root, "", budget_chars=400, focus_files=[str(root / "shop/shipping.py")])
    assert "shop/shipping.py" in focused and focused.index("shop/shipping.py") < focused.index("shop/money.py")
    # the files of the turn: code state of the working memory + editor (owner only)
    memory = "plan\n\n## Code state (updated automatically)\n- project: /p\n- file: shop/tax.py\n"
    editor = SimpleNamespace(file="shop/cart.py", open_files=["shop/report.py"], diagnostics=[{"file": "shop/x.py"}])
    services = SimpleNamespace(working_memory=SimpleNamespace(get=lambda c: memory),
                               editor=SimpleNamespace(current=lambda u: editor))
    assert turn_focus_files(services, "c", "u") == ["shop/tax.py", "shop/cart.py", "shop/report.py", "shop/x.py"]
    assert turn_focus_files(services, "c", "u", restricted=True) == ["shop/tax.py"]
    # no index: the legacy map still works with focus files
    legacy_root = write(tmp_path / "legacy", {"a.py": "def a():\n    pass\n", "b.py": "def b():\n    pass\n"})
    from engine.coding.analysis import code_map
    original = code_map._indexed_repo_map
    code_map._indexed_repo_map = lambda *args, **kwargs: None
    try:
        legacy = repo_map(legacy_root, "", focus_files=["b.py"])
    finally:
        code_map._indexed_repo_map = original
    assert legacy.index("b.py") < legacy.index("a.py")


# --------------------------------------------------------------------------- #
# Spectrum-based fault localization (Ochiai)
# --------------------------------------------------------------------------- #

def test_ochiai_scores_lines_functions_and_files():
    from engine.coding.analysis.spectrum import CaseSpectrum, fold, ochiai, score_lines

    assert ochiai(0, 3, 2) == 0.0 and ochiai(2, 0, 2) == 1.0
    assert abs(ochiai(1, 1, 2) - 1 / 2) < 1e-9                 # 1 / sqrt(2 * 2)
    spectra = [
        CaseSpectrum("t1", True, {"calc.py": {1, 2, 6, 7}, "tests/test_calc.py": {3}}),
        CaseSpectrum("t2", False, {"calc.py": {1, 2, 6, 8}}),
        CaseSpectrum("t3", False, {"calc.py": {1, 2}}),
    ]
    scores, failed, passed = score_lines(spectra, exclude=lambda path: path.startswith("tests/"))
    assert (failed, passed) == (1, 2) and ("tests/test_calc.py", 3) not in scores
    assert scores[("calc.py", 7)] == 1.0 and scores[("calc.py", 6)] == pytest.approx(1 / 2 ** 0.5)
    assert scores[("calc.py", 1)] == pytest.approx(1 / 3 ** 0.5)
    symbols = [SimpleNamespace(name="add", kind="function", start=1, end=2),
               SimpleNamespace(name="sub", kind="function", start=5, end=8)]
    functions, files = fold(scores, lambda path: symbols)
    assert functions[0].name == "sub" and functions[0].line == 7 and files["calc.py"] == 1.0


CALC = {
    "calc.py": "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    if a > 10:\n        return a + b\n    return a - b\n",
    "tests/test_calc.py": ("from calc import add, sub\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\n"
                           "def test_sub_small():\n    assert sub(3, 1) == 2\n\n\ndef test_sub_big():\n"
                           "    assert sub(20, 1) == 19\n"),
}


def test_spectrum_run_collects_per_test_coverage_and_merges_into_localization(tmp_path):
    from engine.coding.analysis import localization, spectrum
    from engine.coding.verification.session import default_executor

    root = write(tmp_path / "proj", CALC)
    facts = localization.ProjectFacts(root)
    result = asyncio.run(spectrum.spectrum(root, ["tests/test_calc.py::test_sub_big"], [], facts.symbols_of,
                                           default_executor, tmp_path / "work", sys.executable, 60,
                                           exclude=localization.is_test_path))
    assert result.usable, result.skipped
    assert (result.failed, result.passed) == (1, 2) and result.tracer in ("coverage", "settrace")
    top = result.functions[0]
    assert (top.path, top.name, top.line, top.score) == ("calc.py", "sub", 7, 1.0)
    assert "Ochiai" in result.note_line() and "calc.py:7 (sub)" in result.note_line()
    # merged: the file ranks first and the deterministic picks start from the suspicious function
    request = "FAILED tests/test_calc.py::test_sub_big - assert 21 == 19"

    async def runner(found, project_facts):
        assert found.failing_tests == ["tests/test_calc.py::test_sub_big"]
        return result

    located = asyncio.run(localization.localize(root, request, spectrum_runner=runner, facts=facts))
    assert located.files[0].path == "calc.py" and "spectrum" in located.sources
    assert any("Ochiai" in reason for reason in located.files[0].reasons)
    assert located.ranges and located.ranges[0].symbol == "sub"
    assert "Spectrum (Ochiai" in located.note() and located.to_dict()["spectrum"]["failed"] == 1


def test_spectrum_degrades_gracefully(tmp_path):
    from engine.coding.analysis import localization, spectrum

    async def broken(command, cwd, timeout_s, env):
        return 1, "boom"

    root = write(tmp_path / "proj", CALC)
    symbols = localization.ProjectFacts(root).symbols_of
    no_tests = asyncio.run(spectrum.spectrum(root, [], [], symbols, broken, tmp_path / "w", sys.executable))
    assert not no_tests.usable and "no failing" in no_tests.skipped
    failed_run = asyncio.run(spectrum.spectrum(root, ["tests/test_calc.py::test_add"], [], symbols, broken,
                                               tmp_path / "w", sys.executable))
    assert not failed_run.usable and "no per-test coverage" in failed_run.skipped
    no_time = asyncio.run(spectrum.spectrum(root, ["tests/test_calc.py::test_add"], [], symbols, broken,
                                            tmp_path / "w", sys.executable, budget_s=1))
    assert no_time.skipped == "no time left"
    # localize() without a usable spectrum is unchanged
    located = asyncio.run(localization.localize(root, "FAILED tests/test_calc.py::test_add - x",
                                                spectrum_runner=lambda r, f: asyncio.sleep(0, failed_run)))
    assert "spectrum" not in located.sources
    # the runner is off for network users, without computer access and in plan mode
    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(localization_spectrum=True)))
    for context in (SimpleNamespace(computer_access=True, restricted=True, plan_mode=False, project_root=root),
                    SimpleNamespace(computer_access=False, restricted=False, plan_mode=False, project_root=root),
                    SimpleNamespace(computer_access=True, restricted=False, plan_mode=True, project_root=root)):
        assert localization.spectrum_runner(services, context) is None
    assert localization.spectrum_runner(services, SimpleNamespace(computer_access=True, restricted=False,
                                                                  plan_mode=False, project_root=root)) is not None
    # a budget too small for the suite stops the session: partial or no spectrum, never an error
    assert spectrum.selection(["a/test_x.py::t", "a/test_x.py::u"], ["b/test_y.py", "c.js"]) == ["a/test_x.py",
                                                                                                "b/test_y.py"]


# --------------------------------------------------------------------------- #
# Goal + plan recitation
# --------------------------------------------------------------------------- #

def test_recitation_cadence_and_content():
    from engine.agents.loop.recitation import build_recitation, recitation_due, recitation_interval

    assert recitation_interval(8, "large") == 8 and recitation_interval(8, "small") == 4
    assert recitation_interval(4, "small") == 3 and recitation_interval(0, "small") == 0
    due = [step for step in range(1, 30) if recitation_due(step, 8, 0)]
    assert due[0] == 8                                          # short turns (< K steps) never get one
    last, notes = 0, []
    for step in range(1, 30):
        if recitation_due(step, 8, last):
            notes.append(step)
            last = step
    assert notes == [8, 16, 24]                                 # at most one note per K steps
    assert not recitation_due(10, 8, 5)                         # a recap at step 5 delays the next one
    text = build_recitation(16, "Make parse_date accept ISO week dates.", ["2. Keep Python 3.8 support"],
                            [("done", "read the code"), ("in_progress", "write tests"), ("pending", "changelog")],
                            ["- edit_file dates.py (parse_date)", "- run_tests tests -> FAILED (1 failing): AssertionError"],
                            ["dates.py"])
    assert text.startswith("[Recitation — step 16] Goal: Make parse_date")
    assert "Open requirements: 2. Keep" in text and "done 1/3" in text and "in progress: write tests" in text
    assert "run_tests tests -> FAILED" in text and "Files changed: dates.py" in text
    assert build_recitation(8, "", [], [], [], []) == ""
    assert len(build_recitation(8, "goal " * 80, ["x" * 200] * 5, [], ["- a" * 100] * 5, ["f"] * 20, 300)) <= 300


class _Model:
    name = "tiny:1b"
    parameter_size = "1B"
    has_tools = True


def test_recitation_notes_in_a_long_turn_of_the_agent_loop():
    from engine.agents.loop.agent_loop import AgentLoop

    loop = AgentLoop.__new__(AgentLoop)
    notes: list[str] = []
    loop.add_note = notes.append
    loop._services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(recitation_every_steps=8)))
    loop._config = SimpleNamespace(model=_Model())
    loop._ctx = SimpleNamespace(conversation_id="recitation-chat")
    loop._request_text = "Fix the rounding of invoice totals. Do not change the public API."
    loop._recitation_interval = None
    loop._recitation_last_step = 0
    loop._recaps_seen = 0
    loop.recitations = 0
    loop.assist = None
    loop.requirements = None
    loop.attempts = None
    loop.tool_log = [("read_file", True), ("edit_file", False)]
    loop.modified_files = [Path("invoice.py")]
    loop._trace = SimpleNamespace(event=lambda *args, **kwargs: None)
    for step in range(12):                                       # small model: K = 4
        loop._maybe_recite(step)
    assert len(notes) == 3 and loop.recitations == 3
    assert notes[0].startswith("[Recitation — step 4] Goal: Fix the rounding of invoice totals.")
    assert "edit_file FAILED" in notes[0] and "invoice.py" in notes[0]
    # a tail recap of the assists counts as a note: the next recitation waits K steps from it
    loop.assist = SimpleNamespace(recap=SimpleNamespace(recaps=1), request_text="")
    loop._maybe_recite(12)
    loop._maybe_recite(13)
    assert len(notes) == 3
    loop._maybe_recite(16)
    assert len(notes) == 4
