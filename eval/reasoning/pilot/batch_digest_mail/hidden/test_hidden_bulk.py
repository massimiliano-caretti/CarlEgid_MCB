import math
import random
from collections import Counter

from digest.gateway import MAX_RECIPIENTS, Gateway
from digest.send import send_digests
from digest.templates import Renderer


def _subscribers(seed, n, languages):
    rng = random.Random(seed)
    return [{"email": f"user{i}@mail.example", "language": rng.choice(languages)} for i in range(n)]


def _check(people):
    gateway, renderer = Gateway(), Renderer()
    assert send_digests(gateway, renderer, people) == len(people)
    expected = sorted((p["email"], f"[weekly/{p['language']}] This week's news") for p in people)
    assert sorted(gateway.outbox) == expected                    # exactly one e-mail each, in their language
    per_language = Counter(p["language"] for p in people)
    assert renderer.renders <= len(per_language)
    assert gateway.calls <= sum(math.ceil(n / MAX_RECIPIENTS) for n in per_language.values())


def test_thirty_thousand_subscribers():
    _check(_subscribers(3, 30_000, ["it", "en", "de", "fr", "es"]))


def test_small_lists():
    _check([])
    _check(_subscribers(1, 1, ["it"]))
    _check(_subscribers(2, 51, ["it"]))
    _check(_subscribers(4, 120, ["it", "en"]))
