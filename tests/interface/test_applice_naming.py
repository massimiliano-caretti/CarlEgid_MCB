"""The names the user sees for the artifacts feature (the owner, 2026-12-14; docs/ARTIFACTS.md "Names the user sees").

One object is an "Applice" (a proper name, the same in every language; Italian plural "Applici", English "Applices"),
the place that lists them is the "Showcase" (Italian "Vetrina"), and the static kinds keep their own name (document,
diagram, code, SVG image). Guarded here:
- no translatable English string (interface, engine msg()/mark(), index.html) and no catalog of any language says
  "artifact" or a translation of it; the tool names the user may see in a request (artifact_read...) and the
  server.artifacts_port setting are the only exceptions;
- every catalog writes "Applice" as it is, and the Showcase with the owner's word for its language;
- a request that says Applice (or the old word) makes one, an "applicazione" or a shop window does not;
- the kind -> noun helper of the interface (artifact_noun.js, in node) and of the engine (naming.py) agree: Documento,
  Diagramma, Codice, Immagine SVG for the static kinds, Applice for every other kind and when no kind is known.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
I18N = ROOT / "interface" / "i18n"
OLD = re.compile(r"artifact|artefa|artefakt|artifakt|артефакт|工件|アーティファクト|아티팩트|τεχνούργημ", re.I)
ALLOWED = ("artifact_read", "artifact_publish", "artifact_list", "artifacts_port")
SHOWCASE = {"it": "Vetrina", "fr": "Vitrine", "de": "Schaufenster", "es": "Escaparate", "pt": "Vitrine", "nl": "Etalage",
            "sv": "Skyltfönster", "pl": "Gablota", "cs": "Výloha", "ro": "Vitrina", "hu": "Kirakat", "ru": "Витрина",
            "uk": "Вітрина", "el": "Βιτρίνα", "zh": "橱窗", "ja": "ショーケース", "ko": "쇼케이스"}


def _says_old_word(text: str) -> bool:
    for word in ALLOWED:
        text = text.replace(word, "")
    return bool(OLD.search(text))


def _catalogs() -> dict[Path, dict]:
    found = {}
    for path in sorted(I18N.rglob("*.json")):
        if path.name == "keys.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            found[path] = data
    return found


def test_no_shown_string_and_no_catalog_says_artifact():
    keys = json.loads((I18N / "keys.json").read_text(encoding="utf-8"))
    assert [key for key in keys if _says_old_word(key)] == []
    wrong = [(path.relative_to(I18N).as_posix(), key[:60]) for path, catalog in _catalogs().items()
             for key, value in catalog.items()
             if _says_old_word(key) or (isinstance(value, str) and _says_old_word(value))]
    assert wrong == []


def test_every_language_writes_applice_as_it_is_and_has_its_showcase():
    for code, word in SHOWCASE.items():
        catalog = json.loads((I18N / f"{code}.json").read_text(encoding="utf-8"))
        assert catalog["Applice"] == "Applice", code
        assert catalog["Showcase"] == word, code
        for key in ("Applices", "Untitled Applice", "Delete the Applice?", "Pinned Applices"):
            assert "Applic" in catalog[key], (code, key)
    italian = json.loads((I18N / "it.json").read_text(encoding="utf-8"))
    assert italian["Applices"] == "Applici" and italian["Delete the Applice?"] == "Eliminare l'Applice?"
    assert (italian["Document"], italian["Diagram"], italian["Code"], italian["SVG image"]) == \
        ("Documento", "Diagramma", "Codice", "Immagine SVG")


def test_the_engine_helper_names_each_kind():
    from engine.assistant.artifacts.naming import made_line, noun_group, reply_wording, updated_line

    assert [noun_group(kind) for kind in ("document", "mermaid", "code", "svg")] == \
        ["document", "diagram", "code", "svg"]
    for kind in ("page", "react", "dashboard", "slides", "voice", "nothing-known", None, "", {"kind": "tracker"}):
        assert noun_group(kind) == "applice", kind
    assert noun_group({"kind": "mermaid"}) == "diagram"
    assert str(made_line("document", "X")) == 'I made the document "X".'
    assert str(made_line("page", "Y")) == 'I made the Applice "Y".'
    assert str(made_line("code", "Z")) == 'I wrote the code "Z".'
    assert str(updated_line({"kind": "svg"}, "W")) == 'I updated the SVG image "W".'
    assert "Applice" in reply_wording("page") and "never" in reply_wording("page")


def test_a_request_that_says_applice_makes_one_and_an_application_does_not():
    from engine.assistant.artifacts import turn_intent as ti

    assert ti.for_turn("Crea un'Applice foglio di calcolo con la spesa", coding=False)["kind"] == "spreadsheet"
    assert ti.for_turn("Make an Applice: a dashboard of sales", coding=False)["kind"] == "dashboard"
    assert ti.for_turn("Crea un artefatto foglio di calcolo", coding=False)["kind"] == "spreadsheet"   # the old word
    assert not ti.for_turn("Scrivi una applicazione Flask", coding=False)
    assert not ti.for_turn("Mostrami la vetrina del negozio", coding=False)       # a shop window is not a request


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_the_interface_helper_names_each_kind_in_italian():
    js = (ROOT / "interface" / "js").as_uri()
    catalog = json.dumps(str(I18N / "it.json"))
    script = f"""
const i18n = await import("{js}/i18n/index.js");
const noun = await import("{js}/components/artifact_noun.js");
const {{ readFileSync }} = await import("node:fs");
i18n.addTranslations(JSON.parse(readFileSync({catalog}, "utf-8")));
const kinds = ["document", "mermaid", "code", "svg", "page", "react", "voice", null, "unknown"];
console.log(JSON.stringify({{
  nouns: kinds.map((kind) => noun.nounOf(kind)),
  record: noun.nounOf({{ kind: "mermaid" }}),
  remove: ["document", "page"].map((kind) => noun.kindText(kind, noun.TEXTS.remove)),
  untitled: [noun.titleOf({{ kind: "code", title: "" }}), noun.titleOf({{ kind: "dashboard" }}),
             noun.titleOf({{ kind: "svg", title: "Logo" }})],
}}));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["nouns"] == ["Documento", "Diagramma", "Codice", "Immagine SVG", "Applice", "Applice", "Applice",
                            "Applice", "Applice"]
    assert out["record"] == "Diagramma"
    assert out["remove"] == ["Eliminare il documento?", "Eliminare l'Applice?"]
    assert out["untitled"][0] == "Codice senza titolo" and out["untitled"][2] == "Logo"
    assert out["untitled"][1] == "Applice senza titolo"
