"""
scripts/dev/person_names.py (sync_export --check-private): every person.json under a data folder gives the names and
ids the export must never carry; a new person is covered by her card alone, technical terms stay allowed.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev" / "person_names.py"


def _module():
    spec = importlib.util.spec_from_file_location("script_person_names", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _card(data: Path, folder: str, **card) -> None:
    path = data / "Synthetic_Person" / folder / "person.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(card), encoding="utf-8")


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    data, root = tmp_path / "data", tmp_path / "export"
    _card(data, "anna_1234/Livia_Serra_2026-01-02", id="livia", first_name="Livia", last_name="Serra")
    _card(data, "Ugo_Bassi_2026-02-03", id="ugo", first_name="Ugo", last_name="Bassi", wake_word="Ehi Ugo")
    _card(data, "anna_1234/Rex_Moss_2026-03-04", id="rex7", first_name="Rex", last_name="Moss", wake_word="Hey Bobby")
    (root / "engine").mkdir(parents=True)
    (root / "engine" / "a.py").write_text(
        "# Livia said so on 7 November\n"            # 1: a first name
        "x = 'serra'  # a greenhouse, lower case\n"   # -: a name counts with its case
        "PERSON = \"LIVIA\"\n"                         # 3: an id in any case
        "if system == 'Darwin': pass\n"               # -: no card named Darwin, and a term anyway
        "who = 'ugolino'\n"                           # -: not a whole word
        "rex7_talks = 1\n"                            # -: an identifier containing the id is not a whole word
        "talk_with(rex7)\n"                           # 7: the id as a word
        "BOBBY = 'call me Bobby'\n"                   # 8: the name in a wake word
        "# Ehi, buongiorno\n",                        # -: a greeting is not a name
        encoding="utf-8")
    (root / "engine" / "b.png").write_bytes(b"Livia")
    return data, root


def test_cards_give_names_ids_and_wake_word_names(tmp_path):
    data, _ = _tree(tmp_path)
    names, ids = _module().words(data)
    assert {"Livia", "Serra", "Ugo", "Bassi", "Rex", "Moss", "Bobby"} <= names and "Ehi" not in names
    assert ids == {"livia", "ugo", "rex7"}


def test_hits_name_the_lines_of_a_person(tmp_path):
    data, root = _tree(tmp_path)
    found = _module().hits(root, ["engine/a.py", "engine/b.png"], data)
    assert [hit.split(":")[1] for hit in found] == ["1", "3", "7", "8"]


def test_terms_stay_allowed_and_no_card_means_no_hit(tmp_path):
    module = _module()
    data, root = tmp_path / "data", tmp_path / "export"
    _card(data, "Cara_Darwin_2026-01-01", id="cara", first_name="Cara", last_name="Darwin")
    root.mkdir()
    (root / "x.py").write_text("if platform.system() == \"Darwin\":\n    pass  # a Darwin Core archive\n"
                               "# Cara Darwin\n", encoding="utf-8")
    assert [hit.split(":")[1] for hit in module.hits(root, ["x.py"], data)] == ["3"]
    assert module.hits(root, ["x.py"], tmp_path / "empty") == []


def test_check_private_runs_the_names_check():
    text = (SCRIPT.parent / "sync_export.py").read_text(encoding="utf-8")
    assert "from person_names import hits" in text and "PERSON NAME?" in text


def test_a_name_hidden_in_an_encoding_is_found(tmp_path):
    module = _module()
    data, root = tmp_path / "data", tmp_path / "export"
    _card(data, "Livia_Serra_2026-01-02", id="livia", first_name="Livia", last_name="Serra")
    root.mkdir()
    (root / "x.py").write_text(
        "MAIN = _text(108, 105, 118, 105, 97)\n"        # 1: code points of the id
        "B = base64.b64decode('TGl2aWE=')\n"            # 2: base64 of the name
        "C = '\\x6c\\x69\\x76\\x69\\x61'\n"           # 3: escapes
        "D = 'aivil'[::-1]\n"                            # 4: backwards
        "SIZES = (120, 600, 1200)\n"                     # -: numbers that are no name
        "TOKEN = 'abcdEFGH'\n",                          # -: a token that decodes to nothing printable
        encoding="utf-8")
    assert [hit.split(":")[1] for hit in module.hits(root, ["x.py"], data)] == ["1", "2", "3", "4"]
