"""
The open program task of a chat: a program request's follow-ups, and what such a task asks for.

Live 2026-11-25 15:20 (a CarlEgid chat): "voglio un immagine di una montagna innevata falla in python" was a program
request (program_request.py), but its follow-ups "eseguilo e fammi vedere" and "mostrami il file png creato" were not:
the third turn ran its eight steps with thinking off (two run_python failures included), and the visual check never
looked at the PNG its script made, because neither message named a picture or a program.

  follow_up(text)                         a short message that works on the task: run it, show it, fix or change it,
                                          the file / the image / the script, "again", "more snow"
  carried(previous, text, turns, person)  the request the task began with when `text` is a follow-up and so is every
                                          user message back to a program request at most `turns` messages ago (a chain
                                          of follow-ups); None otherwise: an ordinary turn stays ordinary
  wants_result(text)                      the request asks for a RESULT made by the program (make / draw / build /
                                          compute..., or a picture), not a question about how to write it
  asks_picture(text)                      the request asks for a picture (an image, a drawing, a chart, PICTURE) or a
                                          picture file by its kind ("il file png", IMAGE_FILE)
  picture_hint(settings, program, origin) one craft line for the turn note (agent.picture_program_hint, off)

Patterns are multilingual user-input data (it, en, fr, es, de, pt, ru, zh, ja: keep all when editing), matched
case-insensitively. Pure text, no model.
"""

from __future__ import annotations

import re

from engine.coding.turn.program_request import is_program_request

FOLLOW_UP_WORDS = 25                    # a follow-up is short: a new long message is a new subject
FOLLOW_UP = re.compile(
    # it
    r"\b(?:esegu\w*|lancia\w*|avvia\w*|fammel[oai]\s+vedere|fammi\s+vedere|fa(?:mmi|i)\s+vedere|mostra\w*|"
    r"fai\s+girare|prova(?:lo|la|\s+a)\b|correggi\w*|sistema\w*|rifa\w*|modific\w*|cambia\w*|aggiungi\w*|"
    r"miglior\w*|togli\w*|metti\w*|ancora|di\s+nuovo|"
    r"(?:il|lo|la|l')\s*(?:file|script|codice|programma|immagine|png|risultato|disegno)|più|meno|"
    # en
    r"run\s+it|execute\w*|show\s+(?:me|it)|let\s+me\s+see|fix\w*|change\w*|modify|add|improve|remove|make\s+it|"
    r"again|the\s+(?:file|image|script|code|program|png|result|picture)|more|less|"
    # fr, es, pt, de
    r"exécute\w*|lance\w*|montre\w*|fais\s+voir|corrige\w*|modifie\w*|ajoute\w*|améliore\w*|encore|"
    r"ejecut\w*|mu[eé]str\w*|enséñame|corrig\w*|cambi\w*|añad\w*|mejor\w*|otra\s+vez|"
    r"execut\w*|mostr\w*|corrij\w*|mud\w*|adicion\w*|melhor\w*|de\s+novo|"
    r"(?:l'|le|la|el|o|a|das|die)\s*(?:fichier|image|imagen|archivo|arquivo|imagem|bild|datei|skript|script)|"
    r"aus(?:führ|f[uü]hr)\w*|führ\w*\s+aus|zeig\w*|korrigier\w*|änder\w*|verbesser\w*|nochmal|noch\s+einmal|"
    # ru
    r"запусти\w*|выполни\w*|покажи\w*|исправ\w*|измени\w*|добав\w*|улучш\w*|ещё|еще|снова|файл\w*|картинк\w*|"
    r"скрипт\w*)\b"
    # zh, ja: no word boundaries
    r"|运行|执行|显示|给我看|展示|修改|修复|改一下|添加|再来|文件|图片|脚本|実行|見せて|表示|直して|修正|変更|追加|もう一度|"
    r"ファイル|画像|スクリプト",
    re.IGNORECASE)
WANTS_RESULT = re.compile(
    r"\b(?:voglio|vorrei|crea\w*|fa(?:mmi|i|lla|llo|re)|genera\w*|costruisc\w*|disegna\w*|realizza\w*|calcola\w*|"
    r"produc\w*|esegu\w*|"
    r"make|create|build|draw|generate|produce|render|plot|compute|calculate|i\s+want|give\s+me|run|"
    r"fais|crée\w*|dessine\w*|génère\w*|construis\w*|calcule\w*|je\s+veux|"
    r"haz|dibuj\w*|construye\w*|calcul\w*|quiero|"
    r"mach\w*|erstell\w*|zeichne\w*|generier\w*|bau\w*|berechne\w*|ich\s+will|ich\s+möchte|"
    r"faça|faz|crie|desenh\w*|gere|construa|calcule|quero|"
    r"сделай\w*|создай\w*|нарисуй\w*|сгенерируй\w*|построй\w*|посчитай\w*|хочу)\b"
    r"|做|画|生成|创建|制作|计算|我想|给我|作って|描いて|計算|ほしい",
    re.IGNORECASE)
PICTURE = re.compile(
    r"\b(?:immagin\w*|foto\w*|disegn\w*|illustrazion\w*|ritratt\w*|quadr[oi]|dipint\w*|grafic[oi]|diagramm\w*|"
    r"logo|logos|icon\w*|sfondo|paesagg\w*|poster|schizz\w*|"
    r"images?|pictures?|photos?|drawings?|draw|illustrations?|portraits?|paintings?|charts?|plots?|graphs?|"
    r"diagrams?|wallpapers?|posters?|sketch\w*|landscapes?|"
    r"dessin\w*|peinture|graphique|diagramme|icône|affiche|paysage|"
    r"imagen\w*|dibuj\w*|ilustraci\w*|retrato|pintura|gráfico|diagrama|logotipo|icono|cartel|paisaje|"
    r"bild\w*|zeichn\w*|porträt|gemälde|grafik|plakat|landschaft|"
    r"imagem|desenh\w*|ilustração|cartaz|paisagem|ícone|"
    r"изображени\w*|картин\w*|рисун\w*|нарису\w*|фото\w*|график\w*|диаграмм\w*|логотип\w*|иконк\w*|пейзаж\w*)\b"
    r"|图片|图像|画|照片|插图|图表|图形|示意图|图标|海报|风景|画像|絵|写真|イラスト|グラフ|チャート|ロゴ|アイコン|ポスター|風景|描",
    re.IGNORECASE)
IMAGE_FILE = re.compile(r"\b(?:png|jpe?g|webp|svg)\b", re.IGNORECASE)   # a picture file named by its kind
WORD = re.compile(r"\w+")
# agent.picture_program_hint (off until an A/B): one line of craft for a picture a program paints, in the turn note
PICTURE_HINT = ("[A picture made by a program] Paint it back to front: a sky gradient, one light source, the far layers "
                "paler and smaller, the main subject large and shaded on the side away from the light, then the "
                "details (texture, highlights); at least 1024 px wide.")


def follow_up(text: str) -> bool:
    """A short message that works on the open task (see FOLLOW_UP)."""
    text = str(text or "")
    return bool(text.strip()) and len(WORD.findall(text)) <= FOLLOW_UP_WORDS and bool(FOLLOW_UP.search(text))


def carried(previous: list[str], text: str, turns: int = 3, person: bool = False) -> str | None:
    """The program request the task began with (oldest last in `previous`: the user's earlier messages, oldest first),
    when `text` and every message after that request are follow-ups; None otherwise."""
    if not follow_up(text):
        return None
    for earlier in list(previous)[::-1][:max(0, int(turns))]:
        if is_program_request(earlier, person=person):
            return earlier
        if not follow_up(earlier):
            return None
    return None


def wants_result(text: str) -> bool:
    """The request asks for something the program MAKES (not how to write it): a make verb or a picture, no question."""
    text = str(text or "")
    return "?" not in text and bool(WANTS_RESULT.search(text) or PICTURE.search(text))


def asks_picture(text: str) -> bool:
    """A picture, or a picture file by its kind ("il file png"), is asked for."""
    return bool(PICTURE.search(str(text or "")) or IMAGE_FILE.search(str(text or "")))


def picture_hint(settings, program: bool, origin: str) -> str:
    """PICTURE_HINT for a program turn whose task asks for a picture, with agent.picture_program_hint on; else ""."""
    on = bool(getattr(getattr(settings, "agent", None), "picture_program_hint", False))
    return PICTURE_HINT if on and program and asks_picture(origin) else ""


__all__ = ["FOLLOW_UP", "WANTS_RESULT", "PICTURE", "PICTURE_HINT", "follow_up", "carried", "wants_result",
           "asks_picture", "picture_hint"]
