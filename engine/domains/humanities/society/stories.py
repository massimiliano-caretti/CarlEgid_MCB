"""
The SAME STORY across outlets: grouping the items of several feeds and comparing how each outlet tells it.

Grouping (group_stories): every item becomes a set of significant word stems (title + the start of the summary,
Italian / English stop words removed, words cut to their first STEM letters so "arrestato" / "arrestata" match).
Two items are the same story when they share at least MIN_SHARED stems and their shared stems weigh at least
MIN_SIMILARITY of the lighter item, each stem weighted by its rarity in the batch (inverse document frequency: a
word every outlet uses today says little). Groups grow from the most similar pairs, and two groups join only when
MORE THAN HALF of the pairs between them are the same story (a majority link): a chain A~B~C of unrelated A and C
never becomes one story, as single linkage made it. Only groups told by two or more outlets are "stories".

Comparison (compare_story), all computed from the published text: what every outlet says (shared terms), what only
one outlet mentions (its distinctive terms: emphasis or omissions of the others), the numbers each one gives, quoted
words, loaded / sensational words, who published first, which items are opinion pieces. The model reads these facts
and writes the comparison; it never invents what an outlet wrote.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from engine.domains.humanities.society.topics import fold

STEM = 6
MIN_SHARED = 2
MIN_SIMILARITY = 0.34
SUMMARY_WORDS = 30

STOP_WORDS = set("""
a ad al alla alle allo agli ai anche ancora che chi ci come con contro cosa da dal dalla dalle dai degli dei del della
delle dello di dopo e ecco era fa fra gli ha hanno ho il in io la le lei lo loro lui ma mai me mentre mi ne negli nei
nel nella nelle nello noi non nostra nostro o ogni oggi ora per perche piu poi pero qua quale quando quanto quella
quelle quello questa queste questo qui se sei senza si sia siamo sono sta su sua sue sui sul sulla sulle suo suoi
tra tre tu tutti tutto un una uno vi voi gia dove essere stato stata stati state fare fatto detto dice dicono anni
anno ieri domani nuovo nuova nuovi nuove primo prima due cosi dell sull all dall nell quell dagli sugli negli
verso oltre almeno puo puoi deve devono molto molti tanto tanti altro altri altra altre sempre dopo durante
articolo proviene
the of and to in for on with at by from is are was were be been it its this that these those as an or but not
after before over about into new says said will has have had his her their they we you he she who what when how
""".split())

LOADED_WORDS = ("shock", "choc", "clamoroso", "clamorosa", "bufera", "strage", "vergogna", "incredibile", "terribile",
                "scandalo", "massacro", "furia", "polemica", "polemiche", "caos", "dramma", "tragedia", "orrore",
                "follia", "disastro", "umiliazione", "trionfo", "attacco", "accusa", "scontro", "rissa", "gelo",
                "terremoto politico", "outrage", "slams", "chaos", "horror", "disaster", "furious", "stunning")

NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:[.\s]\d{3})+|\d+(?:[.,]\d+)?)\s*(%|per cento|percent|euro|€|milioni|"
                    r"miliardi|mila|anni|morti|feriti|km|gradi)?", re.IGNORECASE)
QUOTE = re.compile(r"[«“\"]([^«»“”\"]{3,200})[»”\"]")


@dataclass
class NewsItem:
    """One article of a feed, with what the digest computed about it."""
    source: str                 # the source name ("Corriere della Sera — Politica")
    outlet: str                 # the newspaper
    title: str
    link: str
    date: str = ""              # ISO 8601 (UTC) when the feed gives it
    summary: str = ""
    topic: str = "other"
    subtopic: str = ""          # local items: their own topic
    opinion: bool = False
    local: bool = False
    categories: list[str] = field(default_factory=list)
    author: str = ""
    followed: list[str] = field(default_factory=list)    # the followed topics / words it matches
    audio: str = ""             # a podcast episode: the audio file of the feed item (its enclosure)

    def to_dict(self) -> dict:
        return {key: value for key, value in self.__dict__.items()}


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text).replace("'", " "))       # fold makes a curly apostrophe straight


def stems(text: str) -> dict[str, str]:
    """{stem: first surface word} of the significant words of `text`."""
    found: dict[str, str] = {}
    for word in words(text):
        if len(word) < 3 or word in STOP_WORDS or word.isdigit():
            continue
        found.setdefault(word[:STEM], word)
    return found


def _item_stems(item: NewsItem) -> dict[str, str]:
    summary = " ".join(item.summary.split()[:SUMMARY_WORDS])
    return stems(f"{item.title} {summary}")


def group_stories(items: list[NewsItem], min_outlets: int = 2) -> list[list[NewsItem]]:
    """Groups of items telling the same story, told by at least `min_outlets` outlets (biggest groups first)."""
    if len(items) < 2:
        return []
    sets = [set(_item_stems(item)) for item in items]
    frequency: dict[str, int] = {}
    for found in sets:
        for stem in found:
            frequency[stem] = frequency.get(stem, 0) + 1
    total = len(items)
    weight = {stem: math.log(1 + total / count) for stem, count in frequency.items()}
    mass = [sum(weight[s] for s in found) or 1.0 for found in sets]
    links: dict[tuple[int, int], float] = {}
    for first in range(total):
        for second in range(first + 1, total):
            shared = sets[first] & sets[second]
            if len(shared) < MIN_SHARED:
                continue
            similarity = sum(weight[s] for s in shared) / min(mass[first], mass[second])
            if similarity >= MIN_SIMILARITY:
                links[(first, second)] = similarity
    group_of = list(range(total))
    members: dict[int, list[int]] = {index: [index] for index in range(total)}
    for (first, second), _similarity in sorted(links.items(), key=lambda item: (-item[1], item[0])):
        a, b = group_of[first], group_of[second]
        if a == b:
            continue
        linked = sum(1 for x in members[a] for y in members[b] if (min(x, y), max(x, y)) in links)
        if linked * 2 <= len(members[a]) * len(members[b]):
            continue                                  # the groups only touch: two different stories
        for index in members[b]:
            group_of[index] = a
        members[a] += members.pop(b)
    groups: dict[int, list[NewsItem]] = {}
    for index, item in enumerate(items):
        groups.setdefault(group_of[index], []).append(item)
    stories = [group for group in groups.values() if len({item.outlet for item in group}) >= min_outlets]
    stories.sort(key=lambda group: (-len({item.outlet for item in group}), -len(group)))
    return stories


def matching(items: list[NewsItem], query: str) -> list[NewsItem]:
    """The items about `query` (all its significant words appear in the title or summary)."""
    wanted = set(stems(query))
    if not wanted:
        return []
    return [item for item in items if wanted <= set(_item_stems(item)) | set(stems(item.summary))]


def story_label(group: list[NewsItem]) -> str:
    """The most shared words of a story, as a short label."""
    counts: dict[str, int] = {}
    surface: dict[str, str] = {}
    for item in group:
        for stem, word in _item_stems(item).items():
            counts[stem] = counts.get(stem, 0) + 1
            surface.setdefault(stem, word)
    best = sorted(counts, key=lambda stem: (-counts[stem], stem))[:5]
    return " ".join(surface[stem] for stem in best)


def compare_story(group: list[NewsItem]) -> dict:
    """The computed comparison of one story across its outlets (see the module docstring)."""
    by_outlet: dict[str, list[NewsItem]] = {}
    for item in group:
        by_outlet.setdefault(item.outlet, []).append(item)
    outlet_stems: dict[str, dict[str, str]] = {}
    for outlet, items in by_outlet.items():
        merged: dict[str, str] = {}
        for item in items:
            for stem, word in stems(f"{item.title} {item.summary}").items():
                merged.setdefault(stem, word)
        outlet_stems[outlet] = merged
    common = set.intersection(*(set(found) for found in outlet_stems.values())) if outlet_stems else set()
    any_surface = {stem: word for found in outlet_stems.values() for stem, word in found.items()}
    outlets = []
    for outlet, items in by_outlet.items():
        others = set().union(*(set(found) for name, found in outlet_stems.items() if name != outlet))
        own = [outlet_stems[outlet][stem] for stem in outlet_stems[outlet] if stem not in others]
        text = " ".join(f"{item.title} {item.summary}" for item in items)
        folded = fold(text)
        numbers = []
        for match in NUMBER.finditer(text):
            value = (match.group(1) + (" " + match.group(2) if match.group(2) else "")).strip()
            if value not in numbers and not re.fullmatch(r"(19|20)\d\d", match.group(1)):
                numbers.append(value)
        loaded = [word for word in LOADED_WORDS if re.search(r"\b" + re.escape(word) + r"\b", folded)]
        outlets.append({
            "outlet": outlet,
            "items": [{"title": i.title, "date": i.date, "link": i.link, "source": i.source, "opinion": i.opinion,
                       "summary": i.summary} for i in items],
            "distinctive_terms": own[:15],
            "numbers": numbers[:10],
            "quotes": [q.strip() for q in QUOTE.findall(text)][:5],
            "loaded_words": loaded,
            "opinion_pieces": sum(1 for i in items if i.opinion),
        })
    dated = sorted((item for item in group if item.date[:4].isdigit()), key=lambda item: item.date)
    return {
        "label": story_label(group),
        "outlets": outlets,
        "shared_terms": sorted(any_surface[stem] for stem in common)[:20],
        "first": {"outlet": dated[0].outlet, "date": dated[0].date} if dated else None,
        "missing_numbers": _number_gaps(outlets),
    }


def _number_gaps(outlets: list[dict]) -> list[str]:
    """Numbers given by one outlet and by none of the others (a fact the others omit or tell differently)."""
    gaps = []
    for entry in outlets:
        others = {n for other in outlets if other is not entry for n in other["numbers"]}
        for number in entry["numbers"]:
            if number not in others:
                gaps.append(f"{entry['outlet']}: {number}")
    return gaps[:15]


def render_comparison(comparison: dict) -> str:
    """Markdown of compare_story() for the model and the user."""
    lines = [f"STORY: {comparison['label']}"]
    if comparison.get("first"):
        lines.append(f"First published by {comparison['first']['outlet']} at {comparison['first']['date']}")
    if comparison["shared_terms"]:
        lines.append("Said by every outlet (shared terms): " + ", ".join(comparison["shared_terms"]))
    for entry in comparison["outlets"]:
        lines += ["", f"## {entry['outlet']}"]
        for item in entry["items"]:
            kind = " [OPINION]" if item["opinion"] else ""
            lines.append(f"- {item['title']}{kind} ({item['date'] or 'no date'}) {item['link']}")
            if item["summary"]:
                lines.append(f"  summary: {item['summary']}")
        if entry["distinctive_terms"]:
            lines.append("  only this outlet mentions: " + ", ".join(entry["distinctive_terms"]))
        if entry["numbers"]:
            lines.append("  numbers given: " + ", ".join(entry["numbers"]))
        if entry["quotes"]:
            lines.append("  quoted: " + " | ".join(f"«{q}»" for q in entry["quotes"]))
        if entry["loaded_words"]:
            lines.append("  loaded / sensational words: " + ", ".join(entry["loaded_words"]))
    if comparison["missing_numbers"]:
        lines += ["", "Numbers given by one outlet only: " + "; ".join(comparison["missing_numbers"])]
    return "\n".join(lines)
