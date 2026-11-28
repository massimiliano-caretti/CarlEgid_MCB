"""
Case tables of the routing corpus of the built-in domain agents, run by
tests/unit/domains/framework/test_domain_routing_corpus.py:
  - POSITIVE: for every agent at least 15 realistic requests, Italian and English, that must offer exactly that agent
    (two modules by agent name: positive_a_m, positive_m_w);
  - NEAR_MISS: everyday sentences that contain a common word of a field and must offer nothing;
  - SHARED: requests that legitimately belong to two agents (the expected set);
  - FILES: attached files and file names written in the message;
  - SHARED_EXAMPLES: the agents' declared examples offered together with another agent (every other declared
    example must offer exactly its own agent without embeddings).
"""

from __future__ import annotations

from tests.support.routing_corpus.near_miss import NEAR_MISS
from tests.support.routing_corpus.positive_a_m import POSITIVE_A_M
from tests.support.routing_corpus.positive_m_w import POSITIVE_M_W
from tests.support.routing_corpus.shared_and_files import FILES, SHARED, SHARED_EXAMPLES

POSITIVE: dict[str, list[str]] = {**POSITIVE_A_M, **POSITIVE_M_W}

__all__ = ["FILES", "NEAR_MISS", "POSITIVE", "SHARED", "SHARED_EXAMPLES"]
