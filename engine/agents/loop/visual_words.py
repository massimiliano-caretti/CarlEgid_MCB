"""
The things a picture or a video shows, as words (and what happens in a video: MOTIONS): the multilingual lexicon of
the visual-claims check (visual_claims.py).

concepts(text) -> the set of CONCEPTS named in a text (a mountain, the moon, stars, fog, shading...), in any of the
nine interface languages, so the elements an answer claims can be compared with the elements the visual check saw,
whatever language each was written in. Model-output data (it, en, fr, es, de, pt, ru, zh, ja: keep all when editing):
Latin and Cyrillic words match from a word start (a stem, then any ending); Chinese and Japanese words anywhere.
Code blocks and inline code are not prose: prose() removes them first; affirmed() drops the clauses that deny what
they name ("no horse is visible"). Pure text, no model.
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
               r"tier\b|vogel|pássaro|человек|птиц|олен|cavall|horse|cheval|caballo|pferd|лошад|кон[ья]\b|"
               r"can[ei]\b|dogs?\b|chien|perro|hund|cão|собак|gatt[oi]\b|cats?\b|gato|katze|кошк|кот\b|mucc|cows?\b|"
               r"vache|vaca|kuh\b|коров|pecor|sheep|mouton|oveja|schaf|ovelha|овц|pesc[ei]\b|fish|poisson|pez\b|"
               r"fisch|peixe|рыб", "人|鸟|鹿|動物|马|馬|狗|犬|猫|牛|羊|鱼|魚"),
    "grass": (r"prat[oi]\b|erba|grass|meadow|prairie|\bpré\b|hierba|pradera|wiese|\bgras\b|grama|луг|трав", "草"),
    "rock": (r"rocc(?:ia|e)\b|rupe|rock\b|rocks|cliff|rocher|roca\b|rocas|fels|rocha|скал|камн|утёс", "岩|石"),
    "gradient": (r"gradient|sfumat|sfumatur|dégradé|degradado|farbverlauf|gradiente|градиент", "渐变|グラデーション"),
    "night": (r"nott[ei]|notturn|seral[ei]|night|evening|dusk|nuit|\bsoir|noche|nacht|abend|noite|ноч|вечер",
              "夜|晚"),
    "reflection": (r"rifless|reflection|reflet|reflejo|spiegelung|reflexo|отражени", "倒影|反射"),
    "road": (r"strad[ae]|sentier|road|trail|chemin|camino|sendero|weg\b|straße|caminho|estrada|дорог|тропа",
             "路|道"),
    # motions: what happens in a video (a claim the look did not see is withdrawn at once: MOTIONS)
    "running": (r"corr(?:e|ono|eva|evano|endo|ere)\b|corsa\b|galopp|run\b|runs\b|running|ran\b|gallop|cour(?:t|ent|ir|"
                r"ant)\b|corr(?:iendo|en)\b|renn|läuft\b|laufen\b|correndo|бе[гж]|скач", "跑|奔|走る|走って|駆け"),
    "walking": (r"cammin|passeggi|walk|marche\b|marchent\b|marchant|camin[aoe]|spazier|geht\b|gehend|caminh|"
                r"andando|ид[её]т|шага|ходит|прогул", "走路|行走|散步|漫步|歩"),
    "grazing": (r"pascol|bruc|graz|eat\b|eats\b|eating|feeding|brout|pâtur|mange|past(?:a|ando|ar|ea)\b|comiendo|"
                r"grast|weidet|frisst|pastand|comendo|пас[её]тся|щипл", "吃草|进食|草を食|食べ"),
    "flying": (r"vol(?:a|ano|ando|ava)\b|fly\b|flies|flying|flew|vol(?:e|ent)\b|vuel(?:a|an)\b|volando|fliegt|fliegen|"
               r"voa\b|voando|лет(?:ит|ят|ает)", "飞|飛"),
    "jumping": (r"salt(?:a|ano|ando|ella)\b|jump|leap|saut|spring(?:t|en)\b|прыг", "跳"),
    "swimming": (r"nuot|swim|nag(?:e|ent|eant)\b|nad(?:a|an|ando)\b|schwimm|плыв|плава", "游泳|泳"),
}
# the concepts that say what happens over time: a video's claimed motion no look saw is never told (visual_claims.py)
MOTIONS = frozenset({"running", "walking", "grazing", "flying", "jumping", "swimming"})
CODE = re.compile(r"```.*?(?:```|$)|`[^`\n]*`", re.DOTALL)
# A clause that denies what it names ("no horse is visible", "non si vede il cavallo") claims none of it: the
# negations of the nine languages (model-output data: keep all when editing), clauses cut at , ; : . ! ? and lines
NEGATION = re.compile(
    r"(?<!\w)(?:non|nessun\w*|senza|mai|not|no|none|never|without|isn't|aren't|doesn't|don't|cannot|can't|pas|aucun\w*|"
    r"sans|jamais|sin|ningún|ninguna|nunca|nicht|kein\w*|ohne|nie|não|nenhum\w*|sem|nunca|не|нет|без|никак\w*)(?!\w)"
    r"|没|不|無|ない|ません", re.IGNORECASE)
CLAUSE = re.compile(r"[^,;:.!?\n，；：。！？]+")


@functools.lru_cache(maxsize=1)
def _patterns() -> dict[str, tuple[re.Pattern, re.Pattern | None]]:
    return {name: (re.compile(rf"(?<!\w)(?:{latin})", re.IGNORECASE), re.compile(cjk) if cjk else None)
            for name, (latin, cjk) in CONCEPTS.items()}


def prose(text: str) -> str:
    """The text without its code: fenced blocks and inline code."""
    return CODE.sub(" ", str(text or ""))


def affirmed(text: str) -> str:
    """The text without its clauses that deny something (NEGATION)."""
    return " ".join(clause for clause in CLAUSE.findall(str(text or "")) if not NEGATION.search(clause))


def concepts(text: str) -> set[str]:
    """The CONCEPTS a text names."""
    text = str(text or "")
    if not text.strip():
        return set()
    return {name for name, (latin, cjk) in _patterns().items()
            if latin.search(text) or (cjk is not None and cjk.search(text))}


__all__ = ["CONCEPTS", "MOTIONS", "prose", "affirmed", "concepts"]
