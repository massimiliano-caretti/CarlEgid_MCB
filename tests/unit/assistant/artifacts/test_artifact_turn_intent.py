"""
An artifact asked for by name (engine/assistant/artifacts/turn_intent.py): the kind guessed from the words in the 8
languages, the code / file tools left out unless the request computes on given data, the short note, and the tools the
loop may not bring back; a turn that does not name an artifact (or a coding turn) gets nothing.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import turn_intent as ti


@pytest.mark.parametrize("text, kind", [
    ("Crea un artefatto foglio di calcolo con la spesa settimanale", "spreadsheet"),
    ("Fammi un artefatto: una tabella con il budget mensile", "spreadsheet"),
    ("Make an artifact: a spreadsheet of costs", "spreadsheet"),
    ("Создай артефакт: таблица расходов", "spreadsheet"),
    ("Crea un artefatto documento: una breve guida", "document"),
    ("Scrivimi una lettera di presentazione breve, come artefatto", "document"),     # not slides
    ("做一个工件：一份文档", "document"),
    ("Crea un artefatto presentazione di 4 slide", "slides"),
    ("Erstelle ein Artefakt: eine Präsentation über Katzen", "slides"),
    ("アーティファクトでスライドを作って", "slides"),
    ("Créez un artefact : un tableau de bord des ventes", "dashboard"),
    ("Crea un artefatto cruscotto con un grafico a linee", "dashboard"),
    ("Crea un artefatto con i dati delle vendite", "dashboard"),                      # data words alone
    ("Crea un artefatto lavagna con il piano di un trasloco", "whiteboard"),
    ("Crea un artefacto: una pizarra con ideas", "whiteboard"),
    ("Crea un artefatto diagramma di flusso del processo", "mermaid"),
    ("Crea un artefatto React: un contatore con un'icona", "react"),
    ("Faça um artefato: um jogo interativo da velha", "react"),
    ("Crea un artefatto SVG: un logo con un sole", "svg"),
    ("Crea un artefatto con uno snippet di codice", "code"),
    ("Crea un artefatto: una pagina html di benvenuto", "page"),
    ("Crea un artefatto", None),
])
def test_the_kind_is_guessed_from_the_words(text, kind):
    intent = ti.for_turn(text, coding=False)
    assert intent is not None and intent["kind"] == kind


NEW_KIND_WORDS = {      # 2026-12-14: one request per interface language and kind (English source + 17 catalogs)
    "conceptmap": ["mappa concettuale della fotosintesi", "a mind map of my ideas", "carte mentale du projet",
                   "mapa conceptual de la célula", "mapa conceitual da água", "Mindmap zum Thema Energie",
                   "conceptkaart over klimaat", "mapa myśli o historii", "hartă conceptuală despre apă",
                   "myšlenková mapa o vodě", "fogalomtérkép a vízről", "tankekarta om klimat",
                   "εννοιολογικός χάρτης για το νερό", "ментальная карта по истории", "ментальна карта з історії",
                   "关于水的思维导图", "水についてのマインドマップ", "물에 관한 마인드맵"],
    "timeline": ["linea del tempo della Seconda guerra mondiale", "a timeline of the Roman empire",
                 "frise chronologique de la Révolution", "línea de tiempo de la conquista",
                 "linha do tempo do Brasil", "Zeitleiste der Raumfahrt", "tijdlijn van de Gouden Eeuw",
                 "oś czasu Polski", "axa timpului României", "časová osa českých dějin", "idővonal a honfoglalásról",
                 "tidslinje över Sveriges historia", "χρονολόγιο της αρχαίας Αθήνας", "хронология СССР",
                 "хронологія України", "罗马帝国的时间线", "江戸時代のタイムライン", "조선의 타임라인"],
    "form": ["calcolatrice del mutuo", "a loan calculator", "calculatrice de TVA", "calculadora de propinas",
             "calculadora de juros", "Zinsrechner für ein Sparbuch", "rekenmachine voor btw", "kalkulator kredytu",
             "calculator de dobândă", "kalkulačka hypotéky", "kalkulátor a hitelhez", "kalkylator för lån",
             "αριθμομηχανή δανείου", "калькулятор ипотеки", "калькулятор кредиту", "房贷计算器", "ローンの計算機",
             "대출 계산기", "un modulo di iscrizione al corso"],
    "board": ["bacheca kanban del trasloco", "a kanban board for the launch", "tableau kanban du sprint",
              "tablero de tareas del equipo", "quadro de tarefas da obra", "Kanban für das Projekt",
              "takenbord voor de verhuizing", "tablica zadań zespołu", "panou de sarcini pentru echipă",
              "nástěnka úkolů týmu", "feladattábla a csapatnak", "uppgiftstavla för flytten",
              "πίνακας εργασιών της ομάδας", "доска задач команды", "дошка завдань команди", "项目看板",
              "かんばん で作業管理", "팀 작업 보드"],
}


@pytest.mark.parametrize("kind, text", [(kind, text) for kind, texts in NEW_KIND_WORDS.items() for text in texts])
def test_the_new_kinds_are_named_in_every_language(kind, text):
    assert ti.guess_kind(text) == kind


@pytest.mark.parametrize("text, kind", [
    ("una mappa dei ristoranti di Roma", None),                   # a map is not a concept map
    ("una mappa del progetto con le fasi", None),
    ("un modulo python per leggere i csv", None),                 # nor a Python module a form
    ("explain it in the form of a story", None),
    ("a board game for kids", None), ("a white board of ideas", None),
    ("tablero de control de ventas", None), ("tablero de ajedrez", None),
    ("le notizie in ordine cronologico", None),                   # an order, not a timeline
    ("a dashboard of sales", "dashboard"), ("a keyboard shortcut list", None),
])
def test_the_new_words_steal_nothing(text, kind):
    assert ti.guess_kind(text) == kind


WAVE_TWO_WORDS = {      # 2026-12-14, wave 2: one request per interface language and kind
    "projectmap": ["una mappa del codice di questo progetto", "a code map of ~/code/shop", "carte du code de mon appli",
                   "mapa del código del proyecto", "mapa do código do projeto", "Codekarte für das Projekt",
                   "codekaart van het project", "mapa kodu projektu", "harta codului proiectului",
                   "mapa kódu projektu", "a kód térképe", "kodkarta för projektet", "χάρτης του κώδικα του έργου",
                   "карта кода проекта", "карта коду проєкту", "项目的代码地图", "プロジェクトのコードマップ",
                   "프로젝트 코드 맵", "the dependency graph of my repo", "mappa delle dipendenze del repository",
                   "the code map of my app"],
    "audiosummary": ["un riassunto audio del documento", "an audio summary of this chat", "résumé audio de l'article",
                     "un resumen de audio del informe", "um resumo em áudio do relatório",
                     "Audio-Zusammenfassung des Berichts", "audiosamenvatting van het rapport",
                     "streszczenie audio raportu", "rezumat audio al raportului", "zvukové shrnutí zprávy",
                     "hangos összefoglaló a jelentésről", "ljudsammanfattning av rapporten",
                     "ηχητική περίληψη της αναφοράς", "аудиорезюме отчёта", "аудіорезюме звіту", "报告的音频摘要",
                     "レポートの音声要約", "보고서 오디오 요약"],
    "explainer": ["una spiegazione animata della fotosintesi", "an animated explanation of how DNS works",
                  "explication animée du cycle de l'eau", "explicación animada de la fotosíntesis",
                  "explicação animada da fotossíntese", "animierte Erklärung der Photosynthese",
                  "geanimeerde uitleg van fotosynthese", "animowane wyjaśnienie fotosyntezy",
                  "explicație animată a fotosintezei", "animované vysvětlení fotosyntézy",
                  "animált magyarázat a fotoszintézisről", "animerad förklaring av fotosyntesen",
                  "κινούμενη εξήγηση της φωτοσύνθεσης", "анимированное объяснение фотосинтеза",
                  "анімоване пояснення фотосинтезу", "光合作用的动画讲解", "光合成のアニメーション解説",
                  "광합성 애니메이션 설명", "spiegami il motore a scoppio con un'animazione",
                  "an animated diagram of the heart"],
}


@pytest.mark.parametrize("kind, text", [(kind, text) for kind, texts in WAVE_TWO_WORDS.items() for text in texts])
def test_the_wave_two_kinds_are_named_in_every_language(kind, text):
    assert ti.guess_kind(text) == kind


@pytest.mark.parametrize("text, kind", [
    ("una mappa dei ristoranti di Roma", None), ("una mappa del progetto con le fasi", None),
    ("a mind map of the codebase", "conceptmap"),                 # a mind map stays a concept map
    ("un riassunto del documento", "document"),                   # a summary is not spoken unless asked
    ("a list of my favourite podcasts", None),
    ("a page with an animation of a bouncing ball", "page"), ("una pagina con un'animazione", "page"),
    ("a diagram of the login flow", "mermaid"), ("the code of my app", "react"),
])
def test_the_wave_two_words_steal_nothing(text, kind):
    assert ti.guess_kind(text) == kind


def test_the_wave_two_kinds_are_read_from_the_models_words():
    from engine.tools.artifacts.publish_args import kind_of
    assert [kind_of(word) for word in ("projectmap", "project map", "code map", "audio", "audio summary",
                                       "podcast", "explainer", "animation", "animated explanation")] == [
        "projectmap", "projectmap", "projectmap", "audiosummary", "audiosummary", "audiosummary", "explainer",
        "explainer", "explainer"]


def test_no_intent_without_the_word_or_in_a_coding_turn():
    assert ti.for_turn("crea un foglio di calcolo excel con la spesa", coding=False) is None
    assert ti.for_turn("crea un artefatto foglio di calcolo", coding=True) is None
    assert ti.for_turn("artificial intelligence slides", coding=False) is None


def test_computation_on_given_data_is_recognised():
    assert ti.for_turn("Analizza i dati e crea un artefatto dashboard", False)["compute"] is True
    assert ti.for_turn("Crea un artefatto dal file vendite.csv", False)["compute"] is True
    assert ti.for_turn("Crea un artefatto foglio di calcolo", False, attachments=1)["compute"] is True
    assert ti.for_turn("Crea un artefatto foglio di calcolo con il totale per riga con formula", False)["compute"] is False


def _tools(*names):
    return [SimpleNamespace(name=name) for name in names]


class _Catalogue:
    tools = SimpleNamespace(get=lambda name: SimpleNamespace(name=name))


def test_tools_drop_the_code_and_file_rivals_and_add_publish():
    tools = _tools("web_search", "run_python", "read_file", "write_file", "edit_document", "create_spreadsheet")
    names = [t.name for t in ti.with_tools(_Catalogue(), tools, {"kind": "spreadsheet", "compute": False})]
    assert names == ["web_search", "artifact_publish"]
    computing = [t.name for t in ti.with_tools(_Catalogue(), tools, {"kind": "dashboard", "compute": True})]
    assert computing == ["web_search", "run_python", "read_file", "artifact_publish"]
    assert ti.with_tools(_Catalogue(), tools, None) is tools                    # no intent: the same list
    images = _tools("generate_image", "web_search")
    assert [t.name for t in ti.with_tools(_Catalogue(), images, {"kind": "svg", "compute": False})] == [
        "web_search", "artifact_publish"]
    # no picture asked: no AppliCE gets generate_image (live 2026-12-14: made-up photos of real news); asked: kept
    assert "generate_image" not in [t.name for t in ti.with_tools(_Catalogue(), images, {"kind": "page", "compute": False})]
    assert "generate_image" in [t.name for t in ti.with_tools(_Catalogue(), images, {"kind": "page", "compute": False,
                                                                                     "asked_pictures": True})]
    for kind in ("slides", "document", "whiteboard"):                 # live: slides -> generate_image, no artifact
        assert "generate_image" not in [t.name for t in ti.with_tools(_Catalogue(), images, {"kind": kind, "compute": False})]


def test_withheld_tools_cover_what_the_loop_could_bring_back():
    kept = ti.with_tools(_Catalogue(), _tools("web_search", "run_python"), {"kind": "document", "compute": False})
    withheld = ti.withheld({"kind": "document", "compute": False}, kept)
    assert {"create_document", "create_spreadsheet", "run_python", "write_file"} <= withheld
    assert "artifact_publish" not in withheld and "web_search" not in withheld
    assert "run_python" not in ti.withheld({"kind": "dashboard", "compute": True}, kept + _tools("run_python"))
    assert ti.withheld(None, kept) == frozenset()


@pytest.mark.parametrize("kind", [*ti.FORMATS, None])
@pytest.mark.parametrize("compute", [False, True])
def test_the_note_names_the_one_call_within_its_bound(kind, compute):
    note = ti.turn_note({"kind": kind, "compute": compute})
    assert 0 < len(note) <= ti.MAX_NOTE_CHARS and "artifact_publish(" in note
    if kind:
        assert f'kind="{kind}"' in note and ti.FORMATS[kind] in note
    assert ti.turn_note(None) == ""


@pytest.mark.parametrize("asked", [{}, {"chosen": True}, {"proactive": True}])
@pytest.mark.parametrize("compute", [False, True])
def test_the_react_note_names_the_libraries_and_components_whole(asked, compute):
    """The longest react notes keep their last line: the names fit in MAX_NOTE_CHARS, nothing is cut."""
    note = ti.turn_note({"kind": "react", "compute": compute, **asked})
    assert len(note) <= ti.MAX_NOTE_CHARS and note.endswith("never write the content in the chat.")
    for name in ("three", "chart.js", "framer-motion", "@/components/ui/<name>", "calendar", "sonner toast",
                 "carousel", "command", "chart", "form", "drawer", "input-otp", "resizable"):
        assert name in note, name


# ----- the open artifact's note (chat_turn.py): edits for a small change, a one-sheet book shown as CSV ---------------

def test_the_open_artifact_note_offers_edits_and_shows_a_sheet_as_csv():
    import json

    from engine.assistant.artifacts.chat_turn import sheet_csv, turn_note
    from engine.assistant.artifacts.kinds import sheet_model

    base = {"id": "a" * 32, "title": "T", "version": 2, "truncated": False}
    note = turn_note({**base, "kind": "document", "path": "index.md", "source": "# A"})
    assert 'edits=[{"old"' in note and "full new index.md as content" in note
    csv_text = sheet_csv(json.dumps(sheet_model.from_csv("voce,prezzo,tot\npane,2,=B2*2")))
    assert csv_text == "voce,prezzo,tot\npane,2,=B2*2\n"
    sheet = turn_note({**base, "kind": "spreadsheet", "path": "sheet.json", "source": csv_text, "as_csv": True})
    assert "the whole new sheet as CSV" in sheet and "=B2*2" in sheet and "edits=" not in sheet
    two = {"sheets": [{"name": "A", "cells": {}}, {"name": "B", "cells": {}}]}
    assert sheet_csv(json.dumps(two)) is None and sheet_csv(None) is None


@pytest.mark.parametrize("text, change", [
    ("Nel documento cambia il titolo in «Spesa di sabato».", True), ("Aggiungi una riga: caffè 4", True),
    ("add a row for coffee", True), ("Ändere die Überschrift", True), ("修改标题", True),
    ("che cosa contiene?", False), ("what is my address?", False),
])
def test_a_change_of_the_open_artifact(text, change):
    context = {"id": "a" * 32, "kind": "document", "version": 3}
    found = ti.for_open(text, context)
    assert (found is not None) is change
    if change:
        assert found == {"kind": "document", "compute": False, "artifact_id": "a" * 32, "version": 3}
    assert ti.for_open(text, None) is None


def test_the_reminder_of_an_open_artifact_names_its_id_and_edits():
    from engine.assistant.artifacts.answer_fallback import reminder

    loop = SimpleNamespace(artifact_intent=ti.for_open("cambia il titolo", {"id": "b" * 32, "kind": "document",
                                                                           "version": 2}), tool_log=[], produced_files=[])
    note = reminder(loop, "Procedo con «Lista della Spesa» a meno che tu non indichi diversamente.")
    assert f'artifact_id="{"b" * 32}"' in note and "base_version=2" in note and "edits=" in note
    assert reminder(loop, "Quale documento vuoi cambiare?") == ""
    deck = SimpleNamespace(artifact_intent=ti.for_open("rendi la slide 2 a due colonne", {"id": "c" * 32, "kind": "slides",
                                                                                         "version": 4}), tool_log=[], produced_files=[])
    assert 'ops=[{"op"' in reminder(deck, "Fatto!") and "edits=" not in reminder(deck, "Fatto!")
    code = SimpleNamespace(artifact_intent=ti.for_open("cambia il colore", {"id": "d" * 32, "kind": "react", "version": 1}),
                           tool_log=[], produced_files=[])
    assert "edits=" in reminder(code, "Fatto!") and "ops=" not in reminder(code, "Fatto!")


def test_the_kind_chosen_in_the_composer_wins_without_guessing():
    chosen = ti.for_turn("le spese di novembre", coding=False, kind_hint="spreadsheet")
    assert chosen == {"kind": "spreadsheet", "compute": False, "chosen": True}
    assert ti.for_turn("Crea un artefatto documento", coding=False, kind_hint="slides")["kind"] == "slides"
    assert ti.for_turn("refactor main.py", coding=True, kind_hint="react")["kind"] == "react"   # the user's choice
    assert ti.for_turn("analizza vendite.csv", coding=False, kind_hint="dashboard")["compute"] is True
    assert ti.for_turn("un piano", coding=False, kind_hint="slides", plan=True) is None        # a plan stays a plan
    assert ti.for_turn("ciao", coding=False, kind_hint="nonsense") is None
    assert ti.for_turn("ciao", coding=False, kind_hint=None) is None                           # nothing changes
    note = ti.turn_note(chosen)
    assert note.startswith("The user chose the output: an ARTIFACT (kind spreadsheet).") and len(note) <= ti.MAX_NOTE_CHARS
    assert 'artifact_publish(kind="spreadsheet"' in note
    voice = ti.turn_note(ti.for_turn("leggi questo testo", coding=False, kind_hint="voice"))
    assert 'kind="voice"' in voice and "read aloud" in voice


def test_a_dashboard_on_a_connector_names_the_source_line():
    intent = ti.for_turn("Crea un artefatto cruscotto dei miei task di Todoist", coding=False)
    assert intent == {"kind": "dashboard", "compute": False, "live": True}
    note = ti.turn_note(intent)
    assert "source: s connector=" in note and len(note) <= ti.MAX_NOTE_CHARS
    assert "live" not in ti.for_turn("Crea un artefatto cruscotto delle vendite", coding=False)
    assert "live" not in ti.for_turn("Crea un artefatto documento sul calendario", coding=False)
