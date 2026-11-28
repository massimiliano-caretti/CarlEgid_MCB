"""
The things a picture shows, as words: the multilingual lexicon of the visual-claims check (visual_claims.py).

concepts(text) -> the set of CONCEPTS named in a text (a mountain, the moon, stars, fog, shading...), in any of the
nine interface languages, so the elements an answer claims can be compared with the elements the visual check saw,
whatever language each was written in. Model-output data (it, en, fr, es, de, pt, ru, zh, ja: keep all when editing):
Latin and Cyrillic words match from a word start (a stem, then any ending); Chinese and Japanese words anywhere.
Code blocks and inline code are not prose: prose() removes them first. Pure text, no model.
"""

from __future__ import annotations

import functools
import re

# concept -> (Latin / Cyrillic stems or words, matched at a word start, endings allowed; CJK words, anywhere)
CONCEPTS: dict[str, tuple[str, str]] = {
    "mountain": (r"montagn|mont[ei]\b|picc?h?i\b|picco|vett[ae]|cim[ae]\b|catena montuosa|mountain|peaks?\b|summit|"
                 r"sommet|massif|montañ|cumbre|cordiller|berg\b|berge\b|gebirg|gipfel|montanh|гор[аыу]?\b|вершин",
                 "山|峰|山脈"),
    "snow": (r"nev[ei]\b|innevat|snow|neige|enneig|nieve|nevad|schnee|verschneit|снег|снеж", "雪"),
    "snowfall": (r"nevicat|fiocch|snowfall|falling snow|snowflake|flocon|chute de neige|copos|schneefall|schneeflock|"
                 r"floco|снегопад|снежинк", "降雪|雪花|雪が降"),
    "sky": (r"ciel[oi]?\b|sky|skies|cielo|himmel|céu|неб[оа]", "天空|空"),
    "sun": (r"sol[ei]\b|sun\b|sunset|sunrise|soleil|\bsol\b|sonne|солнц|tramonto|alba\b", "太阳|太陽|夕日"),
    "moon": (r"lun[ae]\b|moon|lune|mond\b|lua\b|лун", "月亮|月"),
    "star": (r"stell[ae]\b|stellat|stars?\b|starry|étoil|estrell|stern[ei]?\b|sternen|estrel|звезд", "星"),
    "cloud": (r"nuvol|nub[ie]|clouds?\b|cloudy|nuage|wolk|nuvem|облак|туч", "云|雲"),
    "tree": (r"alber[oi]|abet[ei]|pin[io]\b|pinet|bosc[oh]|forest|trees?\b|pines?\b|firs?\b|arbre|sapin|forêt|árbol|"
             r"arbol|bosque|baum|bäume|tanne|wald|árvore|floresta|дерев|ёлк|елк|сосн|лес\b|леса", "树|松|森|木"),
    "fog": (r"nebbi|foschi|caligin|fog\b|foggy|mist\b|misty|haze|brouillard|brume|niebla|neblin|nebel|névoa|туман",
            "雾|霧"),
    "water": (r"lag[oh]i?\b|lake|fium[ei]|river|acqua|water|mare\b|sea\b|ocean|lac\b|rivière|riviere|\bmer\b|río\b|"
              r"agua|fluss|wasser|meer|água|озер|рек[аиу]|вод[аыу]|мор[ея]", "湖|河|水|海"),
    "shading": (r"ombr|shadow|shading|shaded|shade\b|sombr|schatten|schattier|sombreado|тен[ьи]|затенен",
                "阴影|影|陰影"),
    "light": (r"luce|luci\b|lumin|bagliore|glow|halo|light\b|lights|lumière|luz\b|licht|brillo|свет|сиян",
              "光"),
    "house": (r"casa\b|baita|rifugio|house|cabin|hut\b|maison|chalet|cabaña|hütte|haus\b|cabana|дом\b|хижин",
              "房|屋|小屋"),
    "living": (r"person[ae]\b|uomo|donn[ae]|animal|uccell|cervo|bird|deer|animaux|oiseau|pájaro|"
               r"tier\b|vogel|pássaro|человек|птиц|олен", "人|鸟|鹿|動物"),
    "grass": (r"prat[oi]\b|erba|grass|meadow|prairie|\bpré\b|hierba|pradera|wiese|\bgras\b|grama|луг|трав", "草"),
    "rock": (r"rocc(?:ia|e)\b|rupe|rock\b|rocks|cliff|rocher|roca\b|rocas|fels|rocha|скал|камн|утёс", "岩|石"),
    "gradient": (r"gradient|sfumat|sfumatur|dégradé|degradado|farbverlauf|gradiente|градиент", "渐变|グラデーション"),
    "night": (r"nott[ei]|notturn|seral[ei]|night|evening|dusk|nuit|\bsoir|noche|nacht|abend|noite|ноч|вечер",
              "夜|晚"),
    "reflection": (r"rifless|reflection|reflet|reflejo|spiegelung|reflexo|отражени", "倒影|反射"),
    "road": (r"strad[ae]|sentier|road|trail|chemin|camino|sendero|weg\b|straße|caminho|estrada|дорог|тропа",
             "路|道"),
}
CODE = re.compile(r"```.*?(?:```|$)|`[^`\n]*`", re.DOTALL)


@functools.lru_cache(maxsize=1)
def _patterns() -> dict[str, tuple[re.Pattern, re.Pattern | None]]:
    return {name: (re.compile(rf"(?<!\w)(?:{latin})", re.IGNORECASE), re.compile(cjk) if cjk else None)
            for name, (latin, cjk) in CONCEPTS.items()}


def prose(text: str) -> str:
    """The text without its code: fenced blocks and inline code."""
    return CODE.sub(" ", str(text or ""))


def concepts(text: str) -> set[str]:
    """The CONCEPTS a text names."""
    text = str(text or "")
    if not text.strip():
        return set()
    return {name for name, (latin, cjk) in _patterns().items()
            if latin.search(text) or (cjk is not None and cjk.search(text))}


__all__ = ["CONCEPTS", "prose", "concepts"]
