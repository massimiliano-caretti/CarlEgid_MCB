"""
Translation QA, in the manner of Xbench / the QA of CAT tools: every finding is computed from the text, none is the
model's opinion.

Per segment (check_unit):
  error    untranslated (empty target); placeholders / tags / escapes missing, added or reordered
           (placeholders.check); numbers different (each language's decimal and grouping separators understood:
           1,234.5 in English = 1.234,5 in Italian = 1 234,5 in French); an approved term of the term base not used;
           a forbidden term used; longer than the length limit (the file's max width, or the one given)
  warning  target identical to the source; double spaces; leading / trailing spaces different from the source;
           end punctuation different (equivalents across scripts: . 。 ? ？ ؟ ; for Greek); spaces before ; : ! ?
           wrong for the target language (French wants a no-break space, Italian / English / Spanish / German none);
           Spanish ¿ ¡ missing; brackets unbalanced compared with the source; a word repeated twice in a row;
           first letter capitalised differently
Across the file (consistency): one source translated in different ways; one target used for different sources.

Back-translation spot check (back_check): the back-translations of a sample of segments compared with their
sources (match score of memory.match_score + the numbers): low scores are the segments a person should read first.
A spot check, not a proof.

CarlEgid's own interface catalogues (interface/i18n): carlegid_report() lists, per language, the strings missing,
extra, empty or still identical to English and the {placeholders} broken; carlegid_catalogue() turns one language
into a Catalogue whose translated file has the exact shape of a catalogue (one minified line).
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from engine.domains.humanities.translation.placeholders import TOKEN, check
from engine.domains.humanities.translation.units import Catalogue, Unit

NUMBER = re.compile(r"(?<![\w.,])[-+−]?\d[\d.,  ' ]*\d(?![\w])|(?<![\w.,])[-+−]?\d(?![\w])")
DECIMAL_COMMA = {"it", "de", "fr", "es", "pt", "ru", "nl", "pl", "cs", "sk", "sl", "hr", "ro", "tr", "sv", "da",
                 "nb", "nn", "no", "fi", "el", "hu", "bg", "uk", "ca", "gl", "eu", "lt", "lv", "et", "id", "vi"}
NO_SPACE_BEFORE = {"it", "en", "es", "de", "pt", "nl", "ru", "pl", "sv", "da", "nb", "fi", "cs", "ro", "el", "tr"}
END_MARKS = {".": ".。।", "?": "?？؟;", "!": "!！", ":": ":：", "…": "…", ";": ";；"}
BRACKETS = ("()", "[]", "{}")
REPEATED = re.compile(r"(?<!\w)(\w{2,})\s+\1(?!\w)", re.IGNORECASE | re.UNICODE)


def _primary(language: str) -> str:
    return (language or "").strip().lower().replace("_", "-").split("-")[0]


def _plain(text: str) -> str:
    return TOKEN.sub(" ", text or "")


def number_values(text: str, language: str) -> list[float]:
    """The numbers of a text read with the decimal / grouping conventions of its language."""
    comma = _primary(language) in DECIMAL_COMMA
    values = []
    for token in NUMBER.findall(_plain(text)):
        raw = token.replace("−", "-").replace(" ", "").replace(" ", "").replace("'", "").replace(" ", "")
        values.append(_value(raw, comma))
    return [v for v in values if v is not None]


def _value(raw: str, decimal_comma: bool) -> float | None:
    if decimal_comma:
        raw = raw.replace(".", "").replace(",", ".")
    else:
        raw = raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _numbers_problem(source: str, target: str, source_language: str, target_language: str) -> str:
    wanted = sorted(number_values(source, source_language))
    if not wanted and not NUMBER.search(_plain(target)):
        return ""
    found = []
    for token in NUMBER.findall(_plain(target)):
        raw = token.replace("−", "-").replace(" ", "").replace(" ", "").replace("'", "").replace(" ", "")
        options = {_value(raw, _primary(target_language) in DECIMAL_COMMA), _value(raw, _primary(source_language) in
                                                                                       DECIMAL_COMMA)}
        options.discard(None)
        found.append(options)
    remaining = list(wanted)
    unmatched = []
    for options in found:
        hit = next((v for v in remaining if v in options), None)
        if hit is None:
            unmatched.append(options)
        else:
            remaining.remove(hit)
    if not remaining and not unmatched:
        return ""
    parts = []
    if remaining:
        parts.append("missing in the target: " + ", ".join(_fmt(v) for v in remaining))
    if unmatched:
        parts.append("not in the source: " + ", ".join(_fmt(min(o)) for o in unmatched))
    return "numbers differ (" + "; ".join(parts) + ")"


def _fmt(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def _end_mark(text: str) -> str:
    stripped = _plain(text).rstrip().rstrip("\"'»”’)]")
    if not stripped:
        return ""
    last = stripped[-1]
    return next((mark for mark, same in END_MARKS.items() if last in same), "")


def check_unit(unit: Unit, source_language: str, target_language: str, termbase=None, max_length: int = 0) -> list[dict]:
    """The findings of one segment: [{"level", "check", "message"}]."""
    findings = []

    def add(level: str, name: str, message: str):
        findings.append({"level": level, "check": name, "message": message})

    source = unit.source or ""
    targets = list(unit.target_plural.values()) if unit.target_plural else [unit.target or ""]
    if not any(t.strip() for t in targets):
        add("error", "untranslated", "no translation")
        return findings
    target = targets[-1]
    language = _primary(target_language)
    for problem in check(unit.plural.get("other", source) if unit.plural else source, target):
        add("error", "placeholders", problem)
    numbers = _numbers_problem(source, target, source_language, target_language)
    if numbers and not unit.plural:
        add("error", "numbers", numbers)
    if termbase is not None:
        from engine.domains.humanities.translation.terms import contains

        for term in termbase.find_terms(source, source_language, target_language):
            if term["approved"] and not any(contains(target, t) for t in term["approved"]):
                add("error", "terminology", f"'{term['source']}' should be translated as "
                    + " / ".join(f"'{t}'" for t in term["approved"]))
            for bad in term["forbidden"]:
                if contains(target, bad):
                    add("error", "terminology", f"forbidden term '{bad}' used for '{term['source']}'")
    limit = unit.max_length or max_length
    for text in targets:
        visible = len(re.sub(r"<[^>]+>", "", text))
        if limit and visible > limit:
            add("error", "length", f"{visible} characters, limit {limit}")
    if target.strip() == source.strip() and len(re.findall(r"[^\W\d_]{2,}", _plain(source))) >= 2:
        add("warning", "same_as_source", "the target is identical to the source")
    if "  " in target and "  " not in source:
        add("warning", "spaces", "double space")
    if (source[:1].isspace(), source[-1:].isspace()) != (target[:1].isspace(), target[-1:].isspace()):
        add("warning", "spaces", "leading / trailing spaces differ from the source")
    source_end, target_end = _end_mark(source), _end_mark(target)
    if source_end != target_end and not (language == "el" and source_end == "?" and target_end == ";"):
        add("warning", "punctuation", f"ends with '{target_end or 'nothing'}', the source with "
                                      f"'{source_end or 'nothing'}'")
    plain_target = _plain(target)
    if language == "fr":
        if re.search(r"\w[;:!?»]", plain_target) or re.search(r"«\w", plain_target):
            add("warning", "punctuation", "French: a no-break space is needed before ; : ! ? » and after «")
        elif re.search(r" [;:!?»]", plain_target):
            add("warning", "punctuation", "French: use a no-break space (U+00A0 / U+202F) before ; : ! ? », "
                                          "not a normal space")
    elif language in NO_SPACE_BEFORE and re.search(r"\w\s+[;:!?](?=\s|$)", plain_target):
        add("warning", "punctuation", f"no space before ; : ! ? in {language}")
    if language == "es":
        if "?" in plain_target and "¿" not in plain_target:
            add("warning", "punctuation", "Spanish: opening ¿ missing")
        if "!" in plain_target and "¡" not in plain_target:
            add("warning", "punctuation", "Spanish: opening ¡ missing")
    for pair in BRACKETS:
        if (_plain(source).count(pair[0]) - _plain(source).count(pair[1])) == 0 and \
                plain_target.count(pair[0]) != plain_target.count(pair[1]):
            add("warning", "brackets", f"unbalanced {pair[0]}{pair[1]}")
    repeated = REPEATED.search(plain_target)
    if repeated and not REPEATED.search(_plain(source)):
        add("warning", "repeated_word", f"'{repeated.group(0)}'")
    first_source = next((c for c in _plain(source) if c.isalpha()), "")
    first_target = next((c for c in plain_target if c.isalpha()), "")
    if first_source and first_target and first_source.isupper() != first_target.isupper() and \
            first_source.lower() != first_source.upper() and first_target.lower() != first_target.upper() and \
            language not in ("de",):
        add("warning", "capitals", "first letter capitalised differently from the source")
    return findings


def check_catalogue(catalogue: Catalogue, source_language: str = "", target_language: str = "", termbase=None,
                    max_length: int = 0, checks: set[str] | None = None, limit: int = 400) -> dict:
    """The findings of every translatable unit plus the consistency checks across the file."""
    source_language = source_language or catalogue.source_language
    target_language = target_language or catalogue.target_language
    units = catalogue.translatable()
    issues, counts = [], defaultdict(int)
    for unit in units:
        for finding in check_unit(unit, source_language, target_language, termbase, max_length):
            if checks and finding["check"] not in checks:
                continue
            counts[finding["check"]] += 1
            if len(issues) < limit:
                issues.append({"key": unit.key, **finding, "source": unit.source[:200],
                               "target": (unit.target or "")[:200]})
    by_source, by_target = defaultdict(set), defaultdict(set)
    for unit in units:
        if unit.translated and not unit.plural:
            by_source[" ".join(unit.source.split())].add((unit.target or "").strip())
            by_target[(unit.target or "").strip().lower()].add(" ".join(unit.source.split()))
    consistency = [{"level": "warning", "check": "consistency", "source": s, "targets": sorted(t)}
                   for s, t in by_source.items() if len(t) > 1]
    consistency += [{"level": "warning", "check": "consistency", "target": t, "sources": sorted(s)}
                    for t, s in by_target.items() if len(s) > 1 and t]
    if checks and "consistency" not in checks:
        consistency = []
    counts["consistency"] += len(consistency)
    errors = sum(1 for i in issues if i["level"] == "error")
    drafts = sum(1 for u in units if u.draft and u.translated)
    return {"source_language": source_language, "target_language": target_language, "units": len(units),
            "errors": errors, "warnings": len(issues) - errors + len(consistency), "drafts_to_review": drafts,
            "counts": dict(sorted((k, v) for k, v in counts.items() if v)), "issues": issues,
            "consistency": consistency[:100], "truncated": len(issues) >= limit}


def back_check(pairs: list[tuple[str, str, str]], source_language: str, threshold: int = 60) -> dict:
    """pairs = (key, source, back-translation): the similarity of each back-translation to its source."""
    from engine.domains.humanities.translation.memory import match_score

    rows = []
    for key, source, back in pairs:
        score = match_score(_loose_case(source), _loose_case(back))
        numbers_ok = sorted(number_values(source, source_language)) == sorted(number_values(back, source_language))
        rows.append({"key": key, "score": score, "numbers_kept": numbers_ok, "source": source[:200],
                     "back_translation": back[:200], "flag": score < threshold or not numbers_ok})
    rows.sort(key=lambda r: (not r["flag"], r["score"]))
    flagged = [r for r in rows if r["flag"]]
    return {"segments": len(rows), "flagged": len(flagged), "threshold": threshold,
            "mean_score": round(sum(r["score"] for r in rows) / len(rows), 1) if rows else None, "rows": rows,
            "note": "a spot check: a low score means a person should read that segment, not that it is wrong"}


def _loose_case(text: str) -> str:
    return (text or "").lower()


def sample(units: list[Unit], count: int) -> list[Unit]:
    """A deterministic spot-check sample: evenly spread over the file, the longer segment of each stretch."""
    translated = [u for u in units if u.translated and not u.plural]
    if len(translated) <= count:
        return translated
    step = len(translated) / count
    picked = []
    for index in range(count):
        stretch = translated[int(index * step):int((index + 1) * step)] or [translated[-1]]
        picked.append(max(stretch, key=lambda u: len(u.source)))
    return picked


# --------------------------------------------------------------------------- #
# CarlEgid's interface catalogues
# --------------------------------------------------------------------------- #

def _catalogue_files(folder: Path) -> tuple[list[str], dict[str, Path]]:
    keys_path = folder / "keys.json"
    if not keys_path.is_file():
        raise ValueError(f"no keys.json in {folder}")
    keys = json.loads(keys_path.read_text(encoding="utf-8"))
    languages = {p.stem: p for p in sorted(folder.glob("*.json")) if p.stem != "keys"}
    return keys, languages


def carlegid_report(folder: Path, languages: list[str] | None = None, examples: int = 20) -> dict:
    keys, files = _catalogue_files(folder)
    report = {"strings": len(keys), "languages": {}}
    for language, path in files.items():
        if languages and language not in languages:
            continue
        catalogue = json.loads(path.read_text(encoding="utf-8"))
        missing = [k for k in keys if k not in catalogue]
        extra = [k for k in catalogue if k not in set(keys)]
        empty = [k for k in keys if k in catalogue and not str(catalogue[k]).strip()]
        same = [k for k in keys if catalogue.get(k) == k and len(re.findall(r"[^\W\d_]{3,}", k)) >= 2]
        broken = []
        for key in keys:
            value = catalogue.get(key)
            if isinstance(value, str) and value.strip():
                problems = check(key, value)
                if problems:
                    broken.append({"key": key, "problems": problems})
        report["languages"][language] = {
            "translated": len(keys) - len(missing) - len(empty), "missing": len(missing), "extra": len(extra),
            "empty": len(empty), "identical_to_english": len(same), "placeholder_problems": len(broken),
            "examples": {"missing": missing[:examples], "placeholder_problems": broken[:examples],
                         "identical_to_english": same[:examples]}}
    return report


def carlegid_catalogue(folder: Path, language: str) -> Catalogue:
    """One interface language as a Catalogue: keys = the English strings, targets = the current translations."""
    keys, files = _catalogue_files(folder)
    current = json.loads(files[language].read_text(encoding="utf-8")) if language in files else {}
    units = [Unit(key, key, current.get(key) or None) for key in keys]
    document = {key: key for key in keys}
    return Catalogue("json", units, "en", language, bilingual=True, has_states=False,
                     extra={"document": document, "paths": {k: (k,) for k in keys}, "root_language": "",
                            "minified": True, "path": str(folder / f"{language}.json")})
