"""Blueprints in a project: charter checks, trace and drift, proofs run and settled, existing facts, the CLI."""

from __future__ import annotations

import json
import time

from engine.coding.blueprint import charter as charters, cli, facts, proofs, review, store, trace
from engine.coding.blueprint.listing import matches
from engine.coding.blueprint.model import Blueprint, Need, Scenario, Step


def _project(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").write_text(
        'import requests\n\n\ndef export(report):  # need: N-01\n    """Make the PDF."""\n    return b"%PDF"\n\n\n'
        'class Report:\n    def page(self):  # need: export-pdf/N-02\n        return 1\n')
    (tmp_path / "src/other.js").write_text("// need: N-77\nexport const x = 1;\n")
    blueprint = Blueprint("export-pdf", "Export", "", [
        Need("N-01", "The person exports the report as PDF", 1, [Scenario("a report", "exported", "it starts %PDF")]),
        Need("N-02", "A report has pages", 2, [Scenario("a report", "paged", "one page")])],
        [Step("S-01", "write export", ["N-01", "N-02"], [], ["src/app.py"])])
    store.save(tmp_path, blueprint)
    return blueprint


def test_globs_mean_one_thing():
    assert matches("src/a/b.py", "src/**") and matches("src/b.py", "src/**")
    assert matches("src/a/b.py", "**/*.py") and matches("b.py", "**/*.py")
    assert not matches("src/a/b.py", "src/*.py") and matches("src/b.py", "src/*.py")
    assert matches("deep/x/test_a.py", "test_*.py")                              # no "/": the file name


def test_the_charter_checks_what_it_can(tmp_path):
    _project(tmp_path)
    (store.charter_path(tmp_path)).write_text(
        "rules:\n  - {id: no-http, kind: no_import, module: requests, where: 'src/**', says: our client only}\n"
        "  - {id: small, kind: line_cap, limit: 5, where: '**/*.py'}\n  - {id: no-js, kind: no_path, where: '*.js'}\n"
        "  - {id: names, kind: prose, says: names say what a thing is}\n"
        "  - {id: ok, kind: command, run: 'python -c \"raise SystemExit(3)\"'}\n")
    charter, problems = charters.load(tmp_path)
    assert problems == [] and len(charter.rules) == 5
    found = {(item.code, item.subject) for item in charters.check(tmp_path, charter, run_commands=True)}
    assert found == {("charter.no_import", "src/app.py"), ("charter.line_cap", "src/app.py"),
                     ("charter.no_path", "src/other.js"), ("charter.command", "ok")}
    assert "names: names say what a thing is" in charter.prose()
    assert not any(item.code == "charter.command" for item in charters.check(tmp_path, charter))   # only when asked


def test_trace_finds_tags_symbols_orphans_and_uses_its_cache(tmp_path):
    blueprint = _project(tmp_path)
    first = trace.index(tmp_path)
    view = first.view("export-pdf")
    assert [(p.path, p.symbol) for p in view.code["N-01"]] == [("src/app.py", "export")]
    assert [(p.path, p.symbol) for p in view.code["N-02"]] == [("src/app.py", "page")]       # qualified tag
    assert [p.path for p in trace.orphans(first, [blueprint])] == ["src/other.js"]
    again = trace.index(tmp_path)
    assert again.read == 0 and again.view("export-pdf").code.keys() == view.code.keys()      # all from the cache
    (tmp_path / "src/other.js").write_text("// nothing\n")
    assert trace.index(tmp_path).read == 1


def test_proofs_fail_first_then_settle_then_drift(tmp_path):
    blueprint = _project(tmp_path)
    made = proofs.skeletons(tmp_path, blueprint)
    assert made.added == ["test_n01_c1_it_starts_pdf", "test_n02_c1_one_page"]
    assert proofs.skeletons(tmp_path, store.load(tmp_path, "export-pdf")).added == []        # never twice
    index = trace.index(tmp_path)
    nodes = proofs.nodes_of(index, blueprint)
    red = proofs.run(tmp_path, [node for items in nodes.values() for node in items])
    assert red.passed and not any(red.passed.values())                                       # red first
    path = tmp_path / made.path
    path.write_text(path.read_text().replace('pytest.fail("proof of N-01 case 1 not written yet")', "assert True"))
    index = trace.index(tmp_path)
    green = proofs.run(tmp_path, proofs.nodes_of(index, blueprint)["N-01"])
    assert proofs.settle(tmp_path, blueprint, index, green, ["N-01"]) == {"N-01": "settled"}
    saved = store.load(tmp_path, "export-pdf")
    assert saved.settled["N-01"]["digest"] == saved.need("N-01").digest()
    assert trace.drift(tmp_path, saved, trace.index(tmp_path).view("export-pdf")) == {}
    (tmp_path / "src/app.py").write_text((tmp_path / "src/app.py").read_text() + "# changed\n")
    assert trace.drift(tmp_path, saved, trace.index(tmp_path).view("export-pdf")) == {"N-01": ["src/app.py changed"]}
    saved.needs[0].scenarios[0].then = "it starts with %PDF-1.7"
    assert "it asks something else now" in trace.drift(tmp_path, saved, trace.index(tmp_path).view("export-pdf"))["N-01"]


def test_review_reads_the_project_once_and_reports_states(tmp_path):
    _project(tmp_path)
    done = review.review(tmp_path, "export-pdf")
    assert done.states == {"N-01": "open", "N-02": "open"}
    assert {item.code for item in done.report.findings} >= {"need.no_proof", "trace.orphans"}
    assert set(done.millis) == {"list", "charter", "trace", "audit"}


def test_existing_facts_are_listed_within_a_budget(tmp_path):
    _project(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_app.py").write_text("def test_a():\n    pass\n\n\nclass TestB:\n    def test_c(self):\n"
                                                "        pass\n")
    found = {item.path: item for item in facts.scan(tmp_path)}
    assert found["src/app.py"].functions == ["export(report)"] and found["src/app.py"].classes == ["Report(page)"]
    assert found["tests/test_app.py"].tests == 2
    text = facts.render(list(found.values()), 120)
    assert text.startswith("Already in the project") and len(text) <= 160
    assert facts.scan(tmp_path)[0].path                                                     # second scan: cache


def test_the_command_line(tmp_path, capsys):
    _project(tmp_path)
    assert cli.main(["--project", str(tmp_path), "--json", "audit", "export-pdf"]) == 0     # medium findings only
    data = json.loads(capsys.readouterr().out)
    assert data["blueprint"] == "export-pdf" and data["waves"] == [["S-01"]]
    assert cli.main(["--project", str(tmp_path), "draft", "Second feature"]) == 0
    assert cli.main(["--project", str(tmp_path), "audit", "missing"]) == 3
    assert cli.main(["--project", str(tmp_path), "schema", "need"]) == 0
    capsys.readouterr()
    assert cli.main(["--project", str(tmp_path), "--json", "trace"]) == 0
    assert "export-pdf" in json.loads(capsys.readouterr().out)["blueprints"]


def test_trace_of_a_large_project_is_fast(tmp_path):
    for folder in range(20):
        (tmp_path / f"pkg{folder}").mkdir()
        for module in range(50):
            body = "\n".join(f"def f{i}(x):\n    return x + {i}" for i in range(40))
            tag = f"  # need: N-{module % 30 + 1:02d}" if module % 3 == 0 else ""
            (tmp_path / f"pkg{folder}/m{module}.py").write_text(f"VALUE = 1{tag}\n{body}\n")
    started = time.perf_counter()
    cold = trace.index(tmp_path)
    cold_s = time.perf_counter() - started
    started = time.perf_counter()
    warm = trace.index(tmp_path)
    warm_s = time.perf_counter() - started
    assert cold.files == 1000 and warm.read == 0
    assert set(cold.code) == {f"N-{module % 30 + 1:02d}" for module in range(0, 50, 3)}
    assert cold_s < 10 and warm_s < 2, (cold_s, warm_s)                         # measured: ~0.5 s cold, ~0.05 s warm
