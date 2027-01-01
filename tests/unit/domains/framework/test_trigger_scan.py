"""
The fast trigger scan (engine/domains/framework/trigger_scan.py) gives exactly the results of the combined trigger
pattern it replaces (finditer for trigger_hits, search for trigger_match) on every input: the routing corpus, the
agents' own triggers and examples, generated long texts with case and Unicode traps, and synthetic trigger sets with
the regex shapes the fast path must handle or refuse (empty matches, backreferences, ASCII boundaries, lookbehinds).
Plus: the case folding it relies on is sound for every lead character, and 20,000 words are scanned fast.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from engine.domains.framework import on_demand, registry, trigger_scan
from engine.domains.framework.on_demand import Candidate


def reference_hits(triggers: tuple[str, ...], text: str) -> list[str]:
    """trigger_hits as it was: the combined pattern's finditer."""
    pattern = on_demand.trigger_pattern(triggers)
    if pattern is None:
        return []
    return list(dict.fromkeys(m.group(0).lower() for m in pattern.finditer(text or "") if m.group(0)))


def reference_match(triggers: tuple[str, ...], text: str) -> str:
    """trigger_match as it was: the combined pattern's search."""
    pattern = on_demand.trigger_pattern(triggers)
    match = pattern.search(text or "") if pattern is not None else None
    return match.group(0) if match else ""


def assert_same(trigger_sets: list[tuple[str, ...]], texts: list[str]) -> None:
    for text in texts:                                   # as a turn does: one text against every trigger set
        for triggers in trigger_sets:
            candidate = Candidate("x", "x", "domain", triggers)
            assert on_demand.trigger_hits(candidate, text) == reference_hits(triggers, text), (triggers[:3], text[:80])
            assert on_demand.trigger_match(candidate, text) == reference_match(triggers, text), (triggers[:3], text[:80])


AGENTS = registry.all_agents()
AGENT_TRIGGERS = [tuple(agent.triggers) for agent in AGENTS if agent.triggers]

SPECIALS = ["İstanbul", "ıi", "ſtar", "Kelvin", "µm", "μm", "straße", "STRASSE", "ΣΊΣΥΦΟΣ", "σίσυφος", "ﬁle", "Ǆ",
            "ǅ", "ǆ", "é", "\u00a0", "\u2003", "\t", "\n\n", "  ", "_", "-", "/", "(", ")", "'", "’", ".", ",", ":",
            "12 kWp", "3,5kVA", "P0420", "p0171", "IPE 200", "HEB300", "H7/g6", "CVE-2024-12345", "ROS 2", "Foo.jl",
            "@benchmark", "ICD-11", "c++", ".net", "C#", "e-mail", "3D", "R", "x"]


def _vocabulary() -> list[str]:
    words = set()
    for triggers in AGENT_TRIGGERS:
        for trigger in triggers:
            text = str(trigger)
            if not text.startswith("re:"):
                words.update(text.split())
    return sorted(words) + "the a of and to in is that it for on with as was di la il che per".split() * 20


def _mutate(word: str, rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.15:
        return word.upper()
    if roll < 0.3:
        return word.title()
    if roll < 0.35:
        return word.swapcase()
    if roll < 0.4:
        return word + rng.choice(["s", "ing", "'s", ".", ",", ")", "-x", "_"])
    if roll < 0.45:
        return rng.choice(["(", "\"", "#", "x", "_"]) + word
    return word


def generated_texts(count: int, words: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    vocabulary = _vocabulary()
    texts = []
    for _ in range(count):
        out = []
        for _ in range(words):
            out.append(rng.choice(SPECIALS) if rng.random() < 0.08 else _mutate(rng.choice(vocabulary), rng))
            out.append(rng.choice([" ", " ", " ", " ", "  ", "\n", "\t", "\u00a0", ""]) if rng.random() < 0.2 else " ")
        texts.append("".join(out))
    return texts


def routing_texts() -> list[str]:
    from tests.unit.domains.framework import test_domain_routing_corpus as corpus

    return [text for text, _files, _expected, _kind in corpus.cases()]


def corpus_texts() -> list[str]:
    """The routing corpus, every agent's examples, and every word trigger (20 per text, side by side)."""
    texts = routing_texts()
    words = []
    for agent in AGENTS:
        texts += list(agent.examples)
        words += [str(t) for t in agent.triggers if not str(t).startswith("re:")]
    texts += [" | ".join(words[i:i + 20]) for i in range(0, len(words), 20)]
    texts += [" ".join(words[i:i + 20]) for i in range(0, len(words), 20)]
    return texts


# --------------------------------------------------------------------------- #
# Equivalence
# --------------------------------------------------------------------------- #

def test_routing_corpus_same_hits_for_every_agent():
    texts = routing_texts()
    assert len(texts) > 500
    assert_same(AGENT_TRIGGERS, texts)


@pytest.mark.slow
def test_whole_corpus_same_hits_for_every_agent():
    """Examples, every word trigger side by side, and the routing corpus as one long message (~1 minute)."""
    assert_same(AGENT_TRIGGERS, corpus_texts()[len(routing_texts()):] + ["\n".join(routing_texts())])


def test_generated_texts_same_hits_for_every_agent():
    assert_same(AGENT_TRIGGERS, generated_texts(count=12, words=250, seed=7) + ["", " ", "x", "\n"])


def test_one_long_generated_text_same_hits_for_every_agent():
    assert_same(AGENT_TRIGGERS, generated_texts(count=1, words=3000, seed=11))


SYNTHETIC: list[tuple[str, ...]] = [
    ("re:x*",),                                            # matches the empty string: the combined pattern decides
    ("foo", "re:(?=bar)"),                                 # zero-width match
    ("re:",),                                              # empty regex
    ("re:(a)\\1", "re:(b)(?(1)c|d)"),                      # backreference, conditional group
    ("re:(?a:\\bcaf)", "re:(?a:\\bstar)"),                 # an ASCII \b may hold inside a Unicode word
    ("re:\\Bing\\b",),                                     # starts inside a word
    ("re:^hello", "re:world$"),
    ("re:(?<!ancient )\\bmanuscripts?\\b", "re:\\bfoo\\b(?!\\s+bar)"),
    ("code review", "re:\\bcode\\b", "code"),               # leftmost-first between overlapping branches
    ("re:\\bcode\\b", "code review"),
    (".net", "c++", "C#", "e-mail", "R", "AI", "3D", "x"),
    ("İstanbul", "ıi", "ſtar", "star", "KELVIN", "µm", "straße", "Σίσυφος", "ﬁle", "ǅ"),
    ("re:\\d+ ?kWp", "re:[PCBU][0-3][0-9A-F]{3}", "re:(?-i:\\bROS ?[12]?\\b)"),
    ("re:[a-z]+ing", "re:\\w+", "re:.{0,3}x"),
    ("re:(?:il |l')?(?:disco|ssd) pieno", "re:\\b(?:mio|tuo)? ?romanzo\\b"),
    ("re:(?i)foo", "re:[", "bar"),                         # invalid parts are dropped
    ("re:(?x) a b c", "re:(?s:a.b)"),
    ("word", "word word", "re:\\bword\\s+word\\b"),
    tuple(f"term{i} next" for i in range(300)) + ("re:\\bterm\\d+\\b",),
]

SYNTHETIC_TEXTS = [
    "", "x", "xxx", "foo bar", "foobar", "hello world", "say hello world", "aa abbc bd", "écafé café star ſtar",
    "singing ing bring", "an ancient manuscript, a manuscripts list", "foo bar foo  baz", "Code   Review of the code",
    "code\nreview", "use .net and c++ or C# via e-mail in 3D with R and AI x", "İSTANBUL istanbul ıI ſTAR KELVIN",
    "ΜM µM straSSe STRASSE ΣΊΣΥΦΟΣ ﬁLE ǄǆǅFILE", "12kWp 3 kWp P0420 p0420 ROS 2 ros 2 ROS2", "il disco pieno l'ssd pieno",
    "tuo romanzo  romanzo mio romanzo", "a\nb a-b axb", "word word word", "term1 next term299 next term42 term7 next",
    "aaab abab", "bcd bd",
]


def test_synthetic_trigger_sets_same_results():
    rng = random.Random(3)
    texts = SYNTHETIC_TEXTS + ["  ".join(SYNTHETIC_TEXTS)]
    texts += [" ".join(rng.choice(SYNTHETIC_TEXTS + SPECIALS) for _ in range(200)) for _ in range(5)]
    assert_same(SYNTHETIC, texts)


def test_fast_scan_is_used_and_refuses_what_it_cannot_lead():
    assert on_demand._triggers(("code review", "re:\\bfoo\\b"))[1] is not None
    leads, anchored = trigger_scan.regex_leads("(?:\\b(?:il |l')?(?:disco|ssd) pieno)")
    assert anchored and {"il di", "l'dis", "disco", "ssd p"} <= {lead[:5] for lead in leads}
    assert trigger_scan.regex_leads("(?:x*)") is None                       # may start anywhere
    assert trigger_scan.regex_leads("(?:[A-Z][a-z]+\\.jl)") is None          # 1-character leads everywhere
    assert trigger_scan.regex_leads("(?a:\\bcaf)")[1] is False              # ASCII \b: not a Unicode boundary
    assert trigger_scan.regex_leads("(?:\\Bing)")[1] is False


def test_decide_offers_identical_on_a_long_message(monkeypatch):
    """The prompt-cache contract: the gate offers the same agents, in the same order, with the same details."""
    import asyncio
    from types import SimpleNamespace

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]),
                               memory=SimpleNamespace(embedding_model=""))
    services = SimpleNamespace(settings=settings)
    candidates = registry.candidates(settings, restricted=False)
    texts = generated_texts(count=3, words=400, seed=5) + corpus_texts()[:200]

    def offers():
        out = []
        for text in texts:
            decision = asyncio.run(on_demand.decide(services, candidates, text, [], [], max_offers=99))
            out.append([offer.to_dict() | {"strength": offer.strength} for offer in decision.offered])
        return out

    fast = offers()
    monkeypatch.setattr(on_demand, "trigger_hits", lambda candidate, text: reference_hits(candidate.triggers, text))
    assert fast == offers()


# --------------------------------------------------------------------------- #
# The case folding is sound: "matches ignoring case" implies "same folded character"
# --------------------------------------------------------------------------- #

def _lead_characters() -> set[str]:
    chars = set("".join(SPECIALS))
    for triggers in AGENT_TRIGGERS:
        for trigger in triggers:
            text = str(trigger).strip()
            if text.startswith("re:"):
                found = trigger_scan.regex_leads(f"(?:{text[3:]})")
                chars.update("".join(found[0]) if found else "")
            elif text:
                chars.update(text.split()[0])
    return chars


def test_case_folding_matches_the_regex_engine_for_every_lead_character():
    every = "".join(chr(code) for code in range(0x110000) if not 0xD800 <= code <= 0xDFFF)
    folded = trigger_scan.fold(every)
    assert len(folded) == len(every)
    for char in sorted(_lead_characters()):
        target = trigger_scan.fold(char)
        for pattern in (re.escape(char), f"[{re.escape(char)}]"):
            for match in re.finditer(pattern, every, re.IGNORECASE):
                assert folded[match.start()] == target, (char, match.group(0))


def test_case_folding_covers_the_ranges_of_the_real_regex_triggers():
    from re import _parser

    every = "".join(chr(code) for code in range(0x110000) if not 0xD800 <= code <= 0xDFFF)
    folded = trigger_scan.fold(every)

    def ranges(items):
        for op, av in items:
            name = getattr(op, "name", "")
            if name == "IN" and any(getattr(o, "name", "") == "RANGE" for o, _ in av):
                yield av
            for child in (av if isinstance(av, (list, tuple)) else ()):
                if isinstance(child, _parser.SubPattern):
                    yield from ranges(child)
                elif isinstance(child, (list, tuple)):
                    for grand in child:
                        if isinstance(grand, _parser.SubPattern):
                            yield from ranges(grand)

    checked = 0
    for triggers in AGENT_TRIGGERS:
        for trigger in triggers:
            text = str(trigger).strip()
            if not text.startswith("re:"):
                continue
            for items in ranges(_parser.parse(f"(?:{text[3:]})", re.IGNORECASE)):
                if not all(getattr(o, "name", "") in ("LITERAL", "RANGE") for o, _ in items):
                    continue
                chars = {chr(v) for o, v in items if getattr(o, "name", "") == "LITERAL"}
                for o, v in items:
                    if getattr(o, "name", "") == "RANGE" and v[1] - v[0] < trigger_scan.MAX_RANGE:
                        chars.update(chr(c) for c in range(v[0], v[1] + 1))
                allowed = {trigger_scan.fold(c) for c in chars}
                cls = "[" + "".join(re.escape(c) for c in sorted(chars)) + "]"
                for match in re.finditer(cls, every, re.IGNORECASE):
                    assert folded[match.start()] in allowed, (text, match.group(0))
                checked += 1
    assert checked > 0


# --------------------------------------------------------------------------- #
# Speed
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("kind", ["repeated", "mixed"])
def test_twenty_thousand_words_are_scanned_fast(kind):
    """Was ~19 s for the 44 agents (0.43 s each); now well under a second. The bound is generous (loaded machines)."""
    text = "word " * 20000 if kind == "repeated" else generated_texts(count=1, words=20000, seed=1)[0]
    candidates = [Candidate(a.name, a.description, "domain", tuple(a.triggers)) for a in AGENTS if a.triggers]
    on_demand._compiled.clear()                                          # cold: compiling counts too
    started = time.perf_counter()
    for candidate in candidates:
        on_demand.trigger_hits(candidate, text)
    assert time.perf_counter() - started < 4.0
