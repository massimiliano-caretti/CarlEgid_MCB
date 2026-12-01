"""
The document language for pandoc's LaTeX (create_document's PDF). Pandoc writes `lang` as a babel option of the class
(\\documentclass[italian]), which needs babel's classic language file (italian.ldf, package texlive-lang-italian).
Without it every PDF fails ("Package babel Error: Unknown option 'italian'"; live 2026-11-08: every Italian PDF of the
day). Babel's own locale files (babel-<code>.ini) ship with babel itself: then the class gets no language and
\\babelprovide loads it from the locale (hyphenation and names as with the classic file).

    pandoc_language_args("it") -> ["-M", "lang=it"] (classic file present)
                               or ["-M", "lang=it", "-V", "babel-lang=", "-V", "header-includes=\\babelprovide..."]
"""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import lru_cache

# pandoc's babel names of the interface languages (the classic .ldf file of each)
BABEL_NAMES = {"it": "italian", "en": "english", "de": "ngerman", "es": "spanish", "fr": "french", "pt": "portuguese",
               "ru": "russian", "ja": "japanese", "zh": "chinese", "nl": "dutch", "ko": "korean", "pl": "polish",
               "sv": "swedish", "el": "greek", "ro": "romanian", "cs": "czech", "hu": "magyar", "uk": "ukrainian"}
CODE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?")


@lru_cache(maxsize=32)
def _found(name: str) -> bool:
    """kpsewhich finds this TeX file (no kpsewhich: assume found, pandoc's default path as before)."""
    binary = shutil.which("kpsewhich")
    if binary is None:
        return True
    try:
        return bool(subprocess.run([binary, name], capture_output=True, text=True, timeout=10).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return True


def pandoc_language_args(language: str | None, latex: bool) -> list[str]:
    """The pandoc arguments of the document language (an invalid code: Italian, the default of the schema)."""
    code = (language or "it").strip()
    code = code if CODE.fullmatch(code) else "it"
    args = ["-M", f"lang={code}"]
    base = code.split("-", 1)[0].lower()
    name = BABEL_NAMES.get(base)
    if not latex or name is None or _found(f"{name}.ldf") or not _found(f"babel-{base}.ini"):
        return args
    return args + ["-V", "babel-lang=", "-V", f"header-includes=\\babelprovide[import={base},main]{{{name}}}"]


__all__ = ["pandoc_language_args"]
