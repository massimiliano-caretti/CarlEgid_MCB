"""
Requests about real events, where a generated picture would be a fake (the owner, 2026-12-14: asked for today's news
laid out in an AppliCE, CarlEgid made up photos of a brawl, an interview and a crash and put them beside the real
headlines; "non deve inventare assolutamente immagini in questi casi").

    about_news(text)       True when the request is about news, current affairs or real events that happened
    NO_FAKE_PICTURE        the tool result given instead of a generated picture in such a turn (model-facing)

Used by generate_image / generate_video (engine/tools/media/generation.py: never run in such a turn), by the artifact
turn's tools (engine/assistant/artifacts/turn_intent.py: generate_image is not offered there) and by the result
verifier (engine/agents/specialists/result_verifier.py: a demand for pictures the request never made is dropped).
"""

from __future__ import annotations

import re

# News, current affairs, reports of what happened, in the interface languages. Stems, lower case.
NEWS = re.compile(
    r"notizi|\bnews\b|telegiornal|\btg\b|giornale radio|cronac|attualit|rassegna stampa|"
    r"prima pagina|titoli (?:di oggi|del giorno)|ultim[ei] or[ae]\b|cosa (?:è|e') successo|accadut|"
    r"headlines?|breaking|current (?:affairs|events)|what happened|press review|"
    r"nouvelles|actualit|journal (?:du jour|télévisé)|ce qui s'est passé|"
    r"noticias|actualidad|qué pasó|"
    r"notícias|atualidade|"
    r"nachrichten|schlagzeilen|tagesschau|aktuelles|was ist passiert|"
    r"nieuws|wiadomości|aktualności|știri|zprávy|hírek|nyheter|ειδήσεις|"
    r"новост|известия|что случилось|новини|"
    r"新闻|时事|头条|ニュース|時事|뉴스",
)

NO_FAKE_PICTURE = (
    "Not generated: this request is about news or real events, and a made-up picture of a real event is a fake "
    "(people, places and scenes that never looked like that). Never generate pictures here. Use only a photo the "
    "source itself published (download_file on its image URL, with the source named under it) or no picture, and "
    "do not tell the user that pictures were made."
)


def about_news(text: str) -> bool:
    """True when the request is about news, current affairs or real events (NEWS)."""
    return bool(NEWS.search(str(text or "").lower()))


__all__ = ["NEWS", "NO_FAKE_PICTURE", "about_news"]
