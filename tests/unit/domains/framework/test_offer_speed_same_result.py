"""
The Agent Gate's per-turn work made cheaper with the same result (TODO_LIST L2.2, the preparation of a turn):
  - similarity.cosine / Vector: the norm of a cached description is taken once, the dot product through map; the
    float is bit for bit the one of the former sum(x * y) / (sqrt(sum(x * x)) * sqrt(sum(y * y)));
  - agent_names.vocabulary: worked out once per (name, label, triggers), the same words, a new set at every call;
  - on_demand.file_match: no file named, no file rule built.
"""

from __future__ import annotations

import asyncio
import math
import random
from types import SimpleNamespace

from engine.domains.framework import agent_names, on_demand
from engine.domains.framework.on_demand import Candidate, file_match, similarity_scores
from engine.domains.framework.similarity import Vector, cosine


def former_cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def test_cosine_is_bit_for_bit_the_former_one():
    rng = random.Random(7)
    for size in (2, 3, 768, 1024):
        for _ in range(40):
            a = [rng.uniform(-1.0, 1.0) for _ in range(size)]
            b = [rng.gauss(0.0, 0.05) for _ in range(size)]
            expected = former_cosine(a, b)
            assert cosine(a, b) == expected and cosine(Vector(a), Vector(b)) == expected
            assert cosine(Vector(a), b) == expected and cosine(a, Vector(b)) == expected
    assert cosine([0.0, 0.0], [1.0, 2.0]) == 0.0 == cosine(Vector([0.0, 0.0]), Vector([1.0, 2.0]))
    assert cosine([1, 2, 3], [3, 2, 1]) == former_cosine([1, 2, 3], [3, 2, 1])      # integers too


def test_a_vector_is_a_list_with_its_norm():
    vector = Vector([3.0, 4.0])
    assert vector == [3.0, 4.0] and isinstance(vector, list) and vector.norm == 5.0
    assert list(vector) == [3.0, 4.0] and Vector().norm == 0.0


def test_similarity_scores_are_the_former_ones_and_the_cache_keeps_the_norms():
    rng = random.Random(3)
    texts = ["a request about stars", "astronomy agent", "star charts", "cooking agent", "ref a", "ref b"]
    vectors = {text: [rng.uniform(-1.0, 1.0) for _ in range(64)] for text in texts}

    async def embed(model, batch):
        return [list(vectors[text]) for text in batch]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="plain-embed")),
                               ollama=SimpleNamespace(embed=embed))
    candidates = [Candidate("astro", "astronomy agent", examples=("star charts",)), Candidate("cook", "cooking agent")]
    on_demand._vectors.clear()
    for _ in range(2):                                   # embedded, then read from the cache
        scores, reference = asyncio.run(similarity_scores(services, texts[0], candidates, ["ref a", "ref b"]))
        request = vectors[texts[0]]
        assert scores == {"astro": max(former_cosine(request, vectors["astronomy agent"]),
                                       former_cosine(request, vectors["star charts"])),
                          "cook": former_cosine(request, vectors["cooking agent"])}
        assert reference == [former_cosine(request, vectors["ref a"]), former_cosine(request, vectors["ref b"]),
                             scores["astro"], scores["cook"]]
    assert all(isinstance(vector, Vector) for vector in on_demand._vectors.values())
    on_demand._vectors.clear()


def test_text_cosines_keep_the_rows_while_the_vectors_are_the_same_objects():
    """PERF-13: the agents' vectors are packed once per set of cached vectors, a new object means new rows."""
    from engine.domains.framework import similarity

    rng = random.Random(4)
    vectors = {text: Vector(rng.uniform(-1.0, 1.0) for _ in range(32)) for text in ("a", "b", "c")}
    query = Vector(rng.uniform(-1.0, 1.0) for _ in range(32))
    found = similarity.text_cosines(query, vectors, ["a", "b", "a", "c"])
    assert found == {text: former_cosine(query, vector) for text, vector in vectors.items()}
    rows = similarity._last_rows
    similarity.text_cosines(query, vectors, ["a", "b", "c"])
    assert similarity._last_rows is rows                                  # the same vectors: the same rows
    vectors["b"] = Vector(vectors["b"])                                   # re-embedded: equal values, a new object
    assert similarity.text_cosines(query, vectors, ["a", "b", "c"]) == found and similarity._last_rows is not rows
    assert similarity.text_cosines(query, vectors, []) == {}


def former_vocabulary(name: str, label: str = "", triggers=()) -> set[str]:
    words = {name.lower()} | set(agent_names.FIELD_NAMES.get(name, ()))
    words |= {word.lower() for word in agent_names.WORD.findall(label or "") if len(word) >= agent_names.STEM_MIN}
    words |= {str(t).lower() for t in triggers if t and not str(t).startswith("re:") and " " not in str(t).strip()
              and len(str(t)) >= agent_names.STEM_MIN}
    return words


def test_vocabulary_is_the_former_one_and_a_new_set_each_time():
    cases = [("astronomy", "Astronomia e stelle", ("telescopio", "re:\\bstar", "two words", "", None, "Orbit")),
             (next(iter(agent_names.FIELD_NAMES)), "", ()), ("cook", None, ["Ricetta", "pasta"])]
    for name, label, triggers in cases:
        first = agent_names.vocabulary(name, label, triggers)
        assert first == former_vocabulary(name, label, triggers)
        first.add("changed by a caller")
        assert agent_names.vocabulary(name, label, triggers) == former_vocabulary(name, label, triggers)
    unhashable = ("orbita", ["not", "hashable"])
    assert agent_names.vocabulary("astro", "", unhashable) == former_vocabulary("astro", "", unhashable)


def test_file_match_without_files_and_with_them():
    candidate = Candidate("garmin", "", files=(".fit", "*.gpx"))
    assert file_match(candidate, []) == ""
    assert file_match(candidate, ["notes.txt", "run.FIT"]) == "run.FIT"
    assert file_match(candidate, ["notes.txt"]) == ""
