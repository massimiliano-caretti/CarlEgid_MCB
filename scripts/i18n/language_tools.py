"""
Adding or completing an interface language cheaply (UNS-19).

The languages of the interface are the LANGUAGES list of interface/js/i18n/index.js (code, name, BCP 47 locale): the
one place to add a language. Everything else follows it: scripts/i18n/extract_i18n.py checks the catalogs of every
language listed there, the engine reads the catalogs found on disk (engine/core/i18n.py), and
tests/tooling/test_language_tools.py fails when a listed language lacks a catalog or a catalog has no language.

Adding a language "xx" (the owner chooses which):
  1. add { code: "xx", name: "<its own name>", locale: "xx-YY" } to LANGUAGES in interface/js/i18n/index.js
  2. python scripts/i18n/language_tools.py --new xx               empty catalogs: start-up + every page (never overwrites)
  3. python scripts/i18n/language_tools.py --todo xx > xx_todo.json   every missing string, {English: ""}, one file
  4. translate the values (keep the {placeholders}), then
     python scripts/i18n/language_tools.py --fill xx xx_todo.json   each string into its own catalog (start-up or page)
  5. python scripts/i18n/extract_i18n.py --check                   must say "ok" for xx

--todo / --fill also complete an existing language after new strings (the same two commands). --fill only adds
missing strings and refuses a translation whose {placeholders} differ from the English; it never changes one already
there.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_i18n  # noqa: E402

CODE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z]+)?$")
INDEX_JS = extract_i18n.INDEX_JS
interface_languages = extract_i18n.interface_languages


def catalog_codes() -> list[str]:
    """The codes that need a catalog: every interface language but English."""
    return [language["code"] for language in interface_languages() if language["code"] != "en"]


def _write(path: Path, catalog: dict[str, str]) -> None:
    """Writes a catalog in the shape its file already has (start-up: one spaced line; pages: compact)."""
    compact = path.parent != extract_i18n.CATALOG_DIR
    if path.exists():
        head = path.read_text(encoding="utf-8")[:400]
        compact = '": "' not in head and '", "' not in head and len(head) > 2
    separators = (",", ":") if compact else (", ", ": ")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog, ensure_ascii=False, separators=separators) + "\n", encoding="utf-8")


def new_language(code: str) -> list[Path]:
    """Empty catalogs for `code` (start-up and every page); an existing one is never touched."""
    made = []
    for page in ("", *extract_i18n.PAGE_CATALOGS):
        path = extract_i18n.catalog_path(code, page)
        if not path.exists():
            _write(path, {})
            made.append(path)
    return made


def missing_strings(code: str) -> dict[str, str]:
    """{English: ""} for every string `code` lacks, sorted (start-up and pages together)."""
    keys = extract_i18n.collect_keys()
    sources = {key: frozenset(files) for key, files in keys.items()}
    missing, _unused, _broken = extract_i18n.catalog_problems(set(keys), code, sources)
    return {key: "" for key in sorted(missing)}


def fill(code: str, translations: dict[str, str]) -> tuple[int, list[str]]:
    """Adds each translated missing string to its own catalog; returns (added, refused keys)."""
    keys = extract_i18n.collect_keys()
    sources = {key: frozenset(files) for key, files in keys.items()}
    placeholders = extract_i18n.PLACEHOLDER
    catalogs: dict[str, dict[str, str]] = {}
    added, refused = 0, []
    for key, value in translations.items():
        if key not in sources or not str(value or "").strip():
            continue
        if set(placeholders.findall(key)) != set(placeholders.findall(str(value))):
            refused.append(key)
            continue
        page = extract_i18n.page_of(set(sources[key]))
        if page not in catalogs:
            catalogs[page] = extract_i18n._read(extract_i18n.catalog_path(code, page)) or {}
        if not str(catalogs[page].get(key, "")).strip():
            catalogs[page][key] = str(value)
            added += 1
    for page, catalog in catalogs.items():
        _write(extract_i18n.catalog_path(code, page), catalog)
    return added, refused


def main() -> None:
    parser = argparse.ArgumentParser(description="Add or complete an interface language")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--list", action="store_true", help="the interface languages (interface/js/i18n/index.js)")
    action.add_argument("--new", metavar="CODE", help="empty catalogs for a language listed in index.js")
    action.add_argument("--todo", metavar="CODE", help="print the missing strings of a language as JSON")
    action.add_argument("--fill", nargs=2, metavar=("CODE", "FILE"), help="add translated strings from a JSON file")
    args = parser.parse_args()
    if args.list:
        for language in interface_languages():
            print(f"{language['code']}\t{language['locale']}\t{language['name']}")
        return
    code = args.new or args.todo or args.fill[0]
    if not CODE.match(code) or code == "en":
        sys.exit(f"not a language code for a catalog: {code!r}")
    if code not in catalog_codes():
        sys.exit(f"{code} is not in LANGUAGES of {INDEX_JS.relative_to(extract_i18n.PROJECT_DIR)}: add it there first")
    if args.new:
        for path in new_language(code):
            print(f"made {path.relative_to(extract_i18n.PROJECT_DIR)}")
    elif args.todo:
        print(json.dumps(missing_strings(code), ensure_ascii=False, indent=1))
    else:
        added, refused = fill(code, json.loads(Path(args.fill[1]).read_text(encoding="utf-8")))
        print(f"{code}: {added} strings added")
        for key in refused:
            print(f"  refused (placeholders differ): {key[:90]!r}", file=sys.stderr)


if __name__ == "__main__":
    main()
