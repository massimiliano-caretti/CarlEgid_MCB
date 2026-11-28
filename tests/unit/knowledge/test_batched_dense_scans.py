"""I219-12 the sub-questions' dense scores in one matrix product (engine/knowledge/index_search.py)."""

from __future__ import annotations

import numpy as np

from tests.unit.knowledge.test_document_rag import FILLER, fake_vector, make_index, run, write


def test_sub_questions_are_scored_in_one_product_with_the_rankings_of_one_scan_each(tmp_path):
    """I219-12: the batched dense scores give every query the dense ranking its own scan gives."""
    from engine.knowledge.index_search import DENSE_CANDIDATES, dense_order

    index, client, _ = make_index(tmp_path)
    topics = ["tomatoes need water in the evening", "the lease of the flat ends in March", "the boiler was serviced",
              "invoices of the suppliers are paid monthly", "the cat eats twice a day"]
    for n, text in enumerate(topics * 3):
        write(tmp_path / "docs", f"note{n}.txt", f"{text}. {FILLER[: 40 + n]}")
    run(index.index_source(index.add_source(str(tmp_path / "docs"), None)["id"]))
    queries = ["when does the lease end", "when to water the tomatoes", "is the boiler serviced"]
    trace: dict = {}
    run(index.search(queries[0], None, top_k=5, subqueries=queries[1:], trace=trace))
    matrix, ids, _ = run(index._matrix_async(None))
    expected: dict = {}
    for query in trace["queries"]:
        vector = np.asarray(fake_vector(index._query_prefix + query), dtype=np.float32)
        scores = matrix @ (vector / (np.linalg.norm(vector) + 1e-9))
        for position, i in enumerate(dense_order(scores, DENSE_CANDIDATES), 1):
            expected.setdefault(ids[i], position)                     # the first query that ranks it, as search
    assert {cid: kinds["dense"] for cid, kinds in trace["all_ranks"].items() if "dense" in kinds} == expected
