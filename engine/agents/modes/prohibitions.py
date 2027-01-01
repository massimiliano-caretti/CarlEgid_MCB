"""
The files and folders a request names, and what its prohibitions protect ("fix a.py without changing b.py", "do not
modify anything under tests/", "no file in src/ except src/a.py").

  files_in(text), folders_in(text)   every file / folder named
  protected_files(text)              those named after the negative verb, exceptions left out
  forbidden_folders(clause)          folders nothing may change in
  prohibited_part(clause)            the clause up to its exception
  allows_only(text)                  a prohibition whose exception names the only things that may change
"""

from __future__ import annotations

import re

FILE_MENTION = re.compile(
    r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|json|ya?ml|toml|ini|cfg|md|rst|txt|html|css|scss|"
    r"go|rs|java|kt|c|h|cc|cpp|hpp|cs|rb|php|sh|sql|vue|svelte|swift|m|r|lua|dart|scala|ex|exs|erl))\b")
FOLDER_MENTION = re.compile(r"(?<![\w/.:-])((?:[\w.-]+/)+)(?![\w/-]|\.\w)")
# After these words a prohibition names what it ALLOWS ("nothing outside src/", "no file except a.py")
EXCEPTION = re.compile(r"\b(outside|except|excluding|other than|besides|apart from|beyond|fuori|al di fuori|tranne|"
                       r"eccetto|salvo|oltre|esclus\w+|en dehors|hors|sauf|excepto|fuera|außerhalb|außer)\b", re.IGNORECASE)
# "any other file in tests/": the folder holds something the request does allow
OTHERS = re.compile(r"\b(others?|else|altr[oaie]|autres?|otr[oa]s?|ander\w+)\b", re.IGNORECASE)
PROTECTED_VERB = re.compile(
    r"\b(don'?t|do not|never|without)\s+(touch|touching|change|changing|modify|modifying|edit|editing)\b"
    r"|\b(leave|keep)\b[^.]{0,40}\b(untouched|unchanged|as it is|as is)\b"
    r"|\bnon (toccare|modificare|cambiare)\b|\bsenza (toccare|modificare|cambiare)\b|\blascia\b[^.]{0,40}\b(com'?è|invariat\w)"
    r"|\bne (touche|modifie) pas\b|\bno (toques|modifiques)\b|\bnicht (ändern|anfassen)\b",
    re.IGNORECASE)


def files_in(text: str) -> list[str]:
    return list(dict.fromkeys(match.group(1) for match in FILE_MENTION.finditer(text or "")))


def folders_in(text: str) -> list[str]:
    """Folders named with their closing slash ("under tests/", "in src/api/")."""
    return list(dict.fromkeys(match.group(1) for match in FOLDER_MENTION.finditer(text or "")))


def prohibited_part(clause: str) -> str:
    """The clause up to its exception: "no file in src/ except a.py" says nothing against a.py."""
    found = EXCEPTION.search(clause or "")
    return clause[:found.start()] if found else clause or ""


def forbidden_folders(clause: str) -> list[str]:
    """
    Folders nothing may change in: "anything under tests/", not "any other file in tests/", "outside src/" nor
    "src/ except src/a.py" (something in the folder is allowed).
    """
    part = prohibited_part(clause)
    allowed = files_in(clause[len(part):]) + folders_in(clause[len(part):])
    return [] if OTHERS.search(part) else [folder for folder in folders_in(part)
                                           if not any(path.startswith(folder) for path in allowed)]


def _after_prohibition(text: str) -> str:
    match = PROTECTED_VERB.search(text or "")
    return text[match.start():] if match else ""


def protected_files(text: str) -> list[str]:
    """Files and folders named AFTER the negative verb ("fix a.py without changing b.py" protects b.py only)."""
    rest = _after_prohibition(text)
    return files_in(prohibited_part(rest)) + forbidden_folders(rest)


def allows_only(text: str) -> bool:
    """A prohibition with an exception that names files or folders: only those may change."""
    rest = _after_prohibition(text)
    allowed = rest[len(prohibited_part(rest)):]
    return bool(files_in(allowed) or folders_in(allowed)) and not protected_files(text)


__all__ = ["FILE_MENTION", "allows_only", "files_in", "folders_in", "forbidden_folders", "prohibited_part",
           "protected_files"]
