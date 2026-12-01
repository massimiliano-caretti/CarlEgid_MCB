"""scripts/bench/live_pages_bench.py and trace_stats.split (Q3): turn time by part, page reads and their outcome."""

import json

from scripts.bench import live_pages_bench, trace_stats

PAGE = "SOURCE [1]\nTITLE: Opening hours\nURL: https://example.org/visit\n\n" + "Open daily 10:00-17:00. " * 20


def test_split_counts_overlapping_calls_once():
    records = [
        {"type": "sample", "reason": "always"},
        {"type": "call", "kind": "step", "time": 110.0, "wall_s": 10.0},
        {"type": "tool", "name": "web_search", "time": 112.0, "duration_s": 2.0, "ok": True},
        {"type": "tool", "name": "fetch_webpage", "time": 118.0, "duration_s": 5.0, "ok": True},
        {"type": "tool", "name": "fetch_webpage", "time": 120.0, "duration_s": 6.0, "ok": False},   # side by side
        {"type": "tool", "name": "view_webpage", "time": 130.0, "duration_s": 3.0, "ok": True},
        {"type": "tool", "name": "memory_recall", "time": 131.0, "duration_s": 0.5, "ok": True},
        {"type": "call", "kind": "check", "time": 140.0, "wall_s": 4.0},
        {"type": "event", "kind": "live_pages", "time": 130.0},
        {"type": "tool", "name": "fetch_webpage", "time": 141.0, "duration_s": None, "ok": True},  # no duration: skipped
    ]
    parts = trace_stats.split(records)
    assert parts == {"model_s": 14.0, "search_s": 2.0, "pages_s": 10.0, "other_tools_s": 0.5,
                     "pages": 3, "pages_failed": 1}


def test_union_of_intervals():
    assert trace_stats._union([]) == 0
    assert trace_stats._union([(0, 2), (1, 3), (5, 6), (5.5, 5.8)]) == 4


def test_collect_split_summary(tmp_path):
    folder = tmp_path / "chat"
    folder.mkdir()
    for number, model_s in enumerate((10.0, 20.0, 30.0)):
        lines = [{"type": "sample", "reason": "always"},
                 {"type": "call", "kind": "step", "time": 100.0, "wall_s": model_s},
                 {"type": "tool", "name": "web_search", "time": 105.0, "duration_s": 1.5, "ok": True}]
        (folder / f"t{number}.jsonl").write_text("\n".join(json.dumps(line) for line in lines))
    groups = trace_stats.collect(tmp_path, 0)
    summary = trace_stats.split_summary(groups["always"])
    assert summary["model_s"] == {"p50": 20.0, "p90": 30.0}
    assert summary["search_s"] == {"p50": 1.5, "p90": 1.5}
    assert "split" not in trace_stats.summary(groups["always"])        # the default output is unchanged


def test_classify_outcomes():
    assert live_pages_bench.classify(True, PAGE) == "ok"
    assert live_pages_bench.classify(True, "SOURCE [1]\nTITLE: x\n\nLoading...") == "no text"
    assert live_pages_bench.classify(True, PAGE + " Subscribe to continue reading.") == "paywall"
    assert live_pages_bench.classify(False, "the page answered HTTP 403; try view_webpage or another source") == "HTTP 403"
    assert live_pages_bench.classify(False, "ReadTimeout: timed out") == "timeout"
    assert live_pages_bench.classify(False, "ConnectError: refused") == "error"


def test_page_reads_match_calls_and_results():
    messages = [
        {"role": "user", "content": "opening hours?"},
        {"role": "assistant", "tool_calls": [
            {"id": "a", "name": "fetch_webpage", "arguments": {"url": "https://example.org/visit"}},
            {"id": "b", "name": "fetch_webpage", "arguments": json.dumps({"url": "https://example.com/x"})}]},
        {"role": "tool", "tool_name": "fetch_webpage", "tool_call_id": "a", "tool_ok": True, "content": PAGE},
        {"role": "tool", "tool_name": "fetch_webpage", "tool_call_id": "b", "tool_ok": False,
         "content": "the page answered HTTP 429; try view_webpage or another source"},
        {"role": "tool", "tool_name": "web_search", "tool_call_id": "c", "tool_ok": True, "content": "[1] t"},
    ]
    reads = live_pages_bench.page_reads(messages)
    assert [(read["url"], read["outcome"]) for read in reads] == [("https://example.org/visit", "ok"),
                                                                   ("https://example.com/x", "HTTP 429")]
    assert reads[0]["detail"] == "" and "HTTP 429" in reads[1]["detail"]


def test_report_rates():
    def row(wall, outcomes, live):
        return {"wall_s": wall, "live_pages": live,
                "split": {"model_s": wall / 2, "search_s": 1.0, "pages_s": 2.0, "other_tools_s": 0.0,
                          "pages": len(outcomes), "pages_failed": 0},
                "pages_read": [{"outcome": outcome} for outcome in outcomes]}

    summary = live_pages_bench.report([row(40.0, ["ok", "HTTP 403"], True), row(60.0, ["timeout", "ok"], True),
                                       row(20.0, [], False)])
    assert summary["turns"] == 3 and summary["turns_with_live_pages"] == 2
    assert summary["wall_s"] == {"p50": 40.0, "p90": 60.0}
    assert summary["outcomes"] == {"ok": 2, "HTTP 403": 1, "timeout": 1}
    assert summary["refusal_rate"] == 0.5
    assert live_pages_bench.report([])["refusal_rate"] is None


def test_staging_folder_inside_data_is_refused(tmp_path):
    assert live_pages_bench.main(["--stage", str(live_pages_bench.PROJECT_DIR / "data" / "x")]) == 2
