"""
scripts/bench/llm_wiki_bench.py on a small synthetic wiki: it runs offline, the planted contradictions are the ones
the check finds (every 97th page off by one year against the other pages of its subject), and the event loop is
never stalled near the 250 ms limit while the wiki works off the loop.
"""

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import llm_wiki_bench  # noqa: E402


def test_the_bench_measures_a_small_wiki():
    result = llm_wiki_bench.measure(pages=600, searches=20)
    assert result["pages"] == 600
    # the off pages 0, 97 and 582 have a twin of their subject (500, 597, 82); 194-485 have none below 600
    assert result["check_counts"]["contradictions"] == 3
    assert result["max_loop_stall_ms"] < 250
    assert result["search_p50_ms"] > 0 and result["cold_load_ms"] > 0
