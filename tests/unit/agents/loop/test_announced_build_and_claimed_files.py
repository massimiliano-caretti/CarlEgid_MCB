"""An announced build and files claimed while a PDF is being made."""

import re

from engine.agents.loop.common import announced_step
from engine.agents.tool_choice.tool_selector import keywords
from engine.tools.files import tex_language


def test_an_announced_fix_or_build_without_a_call_is_caught():
    assert announced_step("C'è un piccolo problema con la classe `PageFrame` che non si trova in ReportLab. "
                          "Correggo e riprovo subito per fare il PDF intero.")
    assert announced_step("Perfetto! Ora preparo un bel ricettario impaginato come un libro. "
                          "Uso Python con ReportLab per avere la massima libertà sulle pagine.")
    assert not announced_step("Ecco il ricettario: lo trovi in outputs/ricettario.pdf. Buona lettura!")
    assert not announced_step("Ora preparo il ricettario con Python. Vuoi anche le foto?")   # a question: the turn ends


def test_the_weather_of_today_here_offers_the_weather_tool():
    patterns = [re.compile(p, re.I) for p, names in keywords.KEYWORD_TOOLS if "weather" in names]
    asked = ("e poi vorrei anche sapere gli spettacoli di teatro più belli di oggi a Torino e il tempo "
             "nel corso di oggi sempre qui a torino")
    assert any(p.search(asked) for p in patterns)
    for not_weather in ("non ho tempo oggi", "il tempo di risposta oggi", "il tempo libero di domani"):
        assert not any(p.search(not_weather) for p in patterns), not_weather


def test_an_italian_pdf_without_babels_classic_file_uses_its_locale(monkeypatch):
    tex_language._found.cache_clear()
    monkeypatch.setattr(tex_language, "_found", lambda name: name == "babel-it.ini")
    args = tex_language.pandoc_language_args("it", latex=True)
    assert args[:2] == ["-M", "lang=it"] and "babel-lang=" in args
    assert args[-1] == "header-includes=\\babelprovide[import=it,main]{italian}"
    assert tex_language.pandoc_language_args("it", latex=False) == ["-M", "lang=it"]
    monkeypatch.setattr(tex_language, "_found", lambda name: True)          # the classic file installed: as before
    assert tex_language.pandoc_language_args("it", latex=True) == ["-M", "lang=it"]
    assert tex_language.pandoc_language_args("x}\\evil", latex=False) == ["-M", "lang=it"]   # never raw TeX


def test_a_closing_answer_naming_a_file_never_made_is_corrected(tmp_path):
    from types import SimpleNamespace

    from engine.agents.loop import claimed_files

    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "ricette_autunno_08nov2026.docx").write_text("x")
    loop = SimpleNamespace(_ctx=SimpleNamespace(workspace=tmp_path, project_root=None, conversation_id="c", language="it"),
                           produced_files=[], _services=None)
    said = ("Ho creato il ricettario completo per te! Il file **ricette_autunno_completo.pdf** è pronto nella cartella "
            "`outputs/`. C'è anche ricette_autunno_08nov2026.docx, pronto.")
    assert claimed_files.missing(loop, said) == ["ricette_autunno_completo.pdf"]
    assert claimed_files.missing(loop, "Ricordi il file TODO.md del progetto?") == []   # only mentioned: not checked
    assert "ricette_autunno_completo.pdf" in claimed_files.correction(loop, ["ricette_autunno_completo.pdf"])


def test_a_betting_answer_keeps_its_help_line():
    from types import SimpleNamespace

    from engine.agents.loop import help_line

    loop = SimpleNamespace(tool_outputs=["... > DISCLAIMER ... Help in Italy: Telefono Verde ... 800 558 822 ..."],
                           _ctx=SimpleNamespace(language="it"))
    assert help_line.missing(loop, "Ecco la schedina: 1 X 2")
    assert "800 558 822" in help_line.with_line(loop, "Ecco la schedina") and "Gioca responsabilmente" in \
        help_line.with_line(loop, "Ecco la schedina")
    assert not help_line.missing(loop, "Ecco la schedina. Numero verde 800558822")
    assert not help_line.missing(SimpleNamespace(tool_outputs=["weather"], _ctx=None), "Ecco")
