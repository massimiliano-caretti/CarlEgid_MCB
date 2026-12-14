"""The names the user sees for the artifacts feature (the owner, 2026-12-14; docs/ARTIFACTS.md "Names the user sees").

One object is an "AppliCE" ("Applicazione di CarlEgid": a proper name written always and only "AppliCE", the same in the
singular and the plural and in every language: l'AppliCE, le AppliCE, two AppliCE; the owner's correction of
2026-12-14), the place that lists them is the "Showcase" (Italian "Vetrina"), and the static kinds keep their own name
(document, diagram, code, SVG image). Guarded here:
- no translatable English string (interface, engine msg()/mark(), index.html) and no catalog of any language says
  "artifact" or a translation of it; the tool names the user may see in a request (artifact_read...) and the
  server.artifacts_port setting are the only exceptions;
- every catalog writes "AppliCE" as it is, and the Showcase with the owner's word for its language;
- no shown string, catalog, interface or engine file, config or user doc writes the name another way: no "Applice",
  "Applici" or "Applices", no other case of the "CE", no plural or case ending glued to it (a Hungarian ending goes
  after a hyphen, AppliCE-t; a Korean particle follows it, AppliCE를);
- a request that says AppliCE (or an older word, typed in any case) makes one, an "applicazione" or a shop window does
  not;
- the kind -> noun helper of the interface (artifact_noun.js, in node) and of the engine (naming.py) agree: Documento,
  Diagramma, Codice, Immagine SVG for the static kinds, AppliCE for every other kind and when no kind is known.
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
# Any spelling of the name, right or wrong: AppliCE, and the wrong Applice, Applici, Applices, AppliCe, AppliCEs, Applicét
NAME = re.compile(r"Appli[cC](?:[eE][sS]?|[iIíé])\w*")
RIGHT = re.compile(r"AppliCE[^\W\d_a-zA-ZÀ-ÿ]*")          # exactly AppliCE, or AppliCE and a Korean particle
NAME_SOURCES = (ROOT / "interface", ROOT / "engine", ROOT / "config", ROOT / "docs" / "ARTIFACTS.md",
                ROOT / "docs" / "TEMPORARY_CHAT.md", ROOT / "docs" / "manual", ROOT / "README.md", ROOT / "DISCLAIMER.md")
TEXT_SUFFIXES = {".py", ".js", ".mjs", ".html", ".json", ".yaml", ".yml", ".md", ".css"}


def _says_old_word(text: str) -> bool:
    for word in ALLOWED:
        text = text.replace(word, "")
    return bool(OLD.search(text))


def _wrong_names(text: str) -> list[str]:
    """The spellings of the name in `text` that are not exactly "AppliCE"."""
    return [found.group(0) for found in NAME.finditer(text) if not RIGHT.fullmatch(found.group(0))]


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
        assert catalog["AppliCE"] == "AppliCE", code
        assert catalog["Showcase"] == word, code
        for key in ("Untitled AppliCE", "Delete the AppliCE?", "Pinned AppliCE", "AppliCE are not available"):
            assert "AppliCE" in catalog[key], (code, key)
    italian = json.loads((I18N / "it.json").read_text(encoding="utf-8"))
    assert italian["Delete the AppliCE?"] == "Eliminare l'AppliCE?" and italian["Your AppliCE"] == "Le tue AppliCE"
    assert (italian["Document"], italian["Diagram"], italian["Code"], italian["SVG image"]) == \
        ("Documento", "Diagramma", "Codice", "Immagine SVG")


def test_no_catalog_file_or_doc_spells_the_name_another_way():
    assert _wrong_names("le AppliCE, AppliCE-t, AppliCE를, AppliCE: x, Applicazione, Applica, Applicato") == []
    assert _wrong_names("Applice Applici Applices AppliCe ApplicE AppliCEs Applicét") == \
        ["Applice", "Applici", "Applices", "AppliCe", "ApplicE", "AppliCEs", "Applicét"]
    keys = json.loads((I18N / "keys.json").read_text(encoding="utf-8"))
    assert [key for key in keys if _wrong_names(key)] == []
    try:           # the versioned files only: a person's own loose copies in the checkout are not shown to anyone
        done = subprocess.run(["git", "ls-files", "-z", "--", *[str(path.relative_to(ROOT)) for path in NAME_SOURCES]],
                              cwd=ROOT, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("not a git checkout")
    wrong = []
    for name in sorted(filter(None, done.stdout.decode("utf-8").split("\0"))):
        path = ROOT / name
        if path.suffix in TEXT_SUFFIXES and path.is_file():
            wrong += [(name, found) for found in _wrong_names(path.read_text(encoding="utf-8", errors="replace"))]
    assert len(wrong) == 0, wrong[:20]


def test_the_engine_helper_names_each_kind():
    from engine.assistant.artifacts.naming import made_line, noun_group, reply_wording, updated_line

    assert [noun_group(kind) for kind in ("document", "mermaid", "code", "svg")] == \
        ["document", "diagram", "code", "svg"]
    for kind in ("page", "react", "dashboard", "slides", "voice", "nothing-known", None, "", {"kind": "tracker"}):
        assert noun_group(kind) == "applice", kind
    assert noun_group({"kind": "mermaid"}) == "diagram"
    assert str(made_line("document", "X")) == 'I made the document "X".'
    assert str(made_line("page", "Y")) == 'I made the AppliCE "Y".'
    assert str(made_line("code", "Z")) == 'I wrote the code "Z".'
    assert str(updated_line({"kind": "svg"}, "W")) == 'I updated the SVG image "W".'
    wording = reply_wording("page")
    assert '"AppliCE"' in wording and '"le AppliCE"' in wording and "never" in wording and _wrong_names(wording) == []


def test_a_request_that_says_applice_makes_one_and_an_application_does_not():
    from engine.assistant.artifacts import turn_intent as ti

    assert ti.for_turn("Crea un'AppliCE foglio di calcolo con la spesa", coding=False)["kind"] == "spreadsheet"
    assert ti.for_turn("Make an AppliCE: a dashboard of sales", coding=False)["kind"] == "dashboard"
    assert ti.for_turn("Crea un'applice foglio di calcolo", coding=False)["kind"] == "spreadsheet"   # lower case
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
    assert out["nouns"] == ["Documento", "Diagramma", "Codice", "Immagine SVG", "AppliCE", "AppliCE", "AppliCE",
                            "AppliCE", "AppliCE"]
    assert out["record"] == "Diagramma"
    assert out["remove"] == ["Eliminare il documento?", "Eliminare l'AppliCE?"]
    assert out["untitled"][0] == "Codice senza titolo" and out["untitled"][2] == "Logo"
    assert out["untitled"][1] == "AppliCE senza titolo"
