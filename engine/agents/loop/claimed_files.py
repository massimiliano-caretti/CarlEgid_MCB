"""
A file the answer names as made must exist (live 2026-11-08: the turn closed by its time after two failed
run_python calls, and the closing answer said a PDF was ready in outputs/ (for example "Il file report.pdf è pronto");
no such file was ever written, and the next two answers told the person to open it).

  missing(loop, text)  the file names of the answer (name.ext without spaces, in a sentence that says it is made: created, ready, saved..., of a document, image, sound, archive...) that are nowhere:
                       not produced in this turn, not in the chat's working folder (outputs/, scripts/...), not in the
                       open project, not among the chat's attachments (data/files/<chat>/)
  correction(...)      the one line the code adds, in the person's language; it is logged as a "final_rewrite"
                       trace event (REASON), counted with the other rewrites (scripts/bench/profile_runs.py --rewrites)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from engine.core.i18n import localized, mark, msg
from engine.core import foreign_dirs

FILE_NAME = re.compile(r"(?<![\w/.-])([\w][\w.-]{0,80}?\.(?:pdf|docx?|xlsx?|pptx?|odt|ods|csv|txt|md|html?|png|jpe?g|"
                       r"svg|gif|webp|mp3|wav|ogg|flac|mid|mp4|webm|zip|tar\.gz|json|tex|epub))\b", re.IGNORECASE)
# the sentence says the file is made (multilingual model-output data): a file only mentioned is not checked
MADE = re.compile(r"\b(?:creat[oaie]|pront[oaie]|salvat[oaie]|generat[oaie]|ho (?:creato|fatto|preparato|scritto)|"
                  r"ecco|trovi|created|ready|saved|generated|here is|here's|erstellt|fertig|creado|listo|créé|prêt|"
                  r"criado|pronto)\b", re.IGNORECASE)
MAX_SCANNED = 5000                                   # files walked at most per folder (a big project stops early)
CORRECTION = mark("Correction: {names} was not created in this turn (the step that should have made it failed), "
                  "so there is nothing to open yet.")
REASON = "Closing answer names a file that was never made: correction added"


def _names_under(root: Path | None) -> set[str]:
    found: set[str] = set()
    if root is None or not Path(root).is_dir():
        return found
    for count, (folder, dirs, files) in enumerate(foreign_dirs.walk(root)):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
        found.update(name.lower() for name in files)
        if count > MAX_SCANNED or len(found) > MAX_SCANNED:
            break
    return found


def missing(loop: Any, text: str) -> list[str]:
    names = []
    claimed = " ".join(sentence for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or "") if MADE.search(sentence))
    for match in FILE_NAME.finditer(claimed):
        name = match.group(1).strip().split("/")[-1]
        if name.lower() not in (n.lower() for n in names):
            names.append(name)
    if not names:
        return []
    context = getattr(loop, "_ctx", None)
    known = {Path(str(item.get("path") or item.get("name") or "")).name.lower()
             for item in getattr(loop, "produced_files", None) or [] if isinstance(item, dict)}
    known |= _names_under(getattr(context, "workspace", None))
    known |= _names_under(getattr(context, "project_root", None))
    files_dir = getattr(getattr(getattr(getattr(loop, "_services", None), "settings", None), "paths", None), "files_dir", None)
    if files_dir is not None:                        # the chat's attachments (uploaded or delivered), now and before
        chat = str(getattr(context, "conversation_id", "") or "-")
        known |= _names_under(Path(files_dir) / chat)
        try:
            from engine.storage.temporary_chat.registry import chat_folder

            known |= _names_under(chat_folder(Path(files_dir), chat, "files"))
        except ValueError:                           # not a chat id: nothing more to look at
            pass
    return [name for name in names if name.lower() not in known]


def correction(loop: Any, names: list[str]) -> str:
    trace = getattr(loop, "_trace", None)
    if trace is not None:                            # counted with the other rewrites of real use
        trace.event("final_rewrite", REASON, problem=True)
    language = getattr(getattr(loop, "_ctx", None), "language", "") or ""
    return localized(msg(CORRECTION, names=", ".join(names[:3])), language)


__all__ = ["CORRECTION", "REASON", "correction", "missing"]
