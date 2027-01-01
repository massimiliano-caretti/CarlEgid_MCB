"""
The project map kind's two files: the simple source a model writes, and the data the scan writes.

  projectmap.md   '# Title', an optional plain line under it, 'folder: <the project's folder>' (~ and paths relative
                  to the chat's project; 'cartella:', 'path:', 'progetto:', 'dossier:', 'carpeta:', 'ordner:'... and a
                  bare line that is a path are read too), 'exclude: tests, docs' (folders left out, optional)
  parse(text)     {"title", "subtitle", "folder", "exclude": [...]}
  to_markdown(d)  the same written back (parse(to_markdown(d)) == d)
  projectmap.json written by CarlEgid's scan (engine/tools/artifacts/project_scan.py), never by the model:
                  {"version": 1, "root": "~/code/app", "name", "scanned": ISO time, "files": [{"p": path, "l": "python" |
                  "js" | "ts", "s": bytes, "n": lines, "i": [indices of the files it imports], "x": [packages],
                  "d": [standard library names], "e": 1 for an entry point, "a": its own one-line description,
                  "h": its first lines (optional; secrets masked by the scan)}],
                  "left": {"cap" | "big" | "rules" | "excluded" | "venv" | "time" | "unread": count}}
  data(value)     that data checked: bad entries dropped or emptied, indices kept inside the list, sizes bounded
"""

from __future__ import annotations

import re

MAX_FILES = 5000
MAX_TEXT = 200
MAX_HEAD = 1000                       # a file's first lines (project_scan.PREVIEW_CHARS)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
LANGUAGES = ("python", "js", "ts")
LEFT = ("cap", "big", "rules", "excluded", "venv", "time", "unread")
_HEADING = re.compile(r"^#\s*(.+?)\s*#*$")
_FOLDER = re.compile(r"^(?:[-*]\s*)?(?:folder|path|project|root|repo(?:sitory)?|cartella|percorso|progetto|dossier|"
                     r"chemin|carpeta|ruta|pasta|caminho|ordner|pfad|map|mappa)\s*[:=]\s*(.+)$", re.I)
_EXCLUDE = re.compile(r"^(?:[-*]\s*)?(?:exclude|ignore|skip|escludi|ignora|exclure|excluir|ausschließen|ignorieren)\s*"
                      r"[:=]\s*(.*)$", re.I)
_PATH = re.compile(r"^(?:~|/|[A-Za-z]:[\\/]|\.{1,2}/)\S*$")


def _clean(text: str) -> str:
    return " ".join(str(text).replace("`", "").split()).strip("'\"")[:MAX_TEXT]


def parse(text: str) -> dict:
    data = {"title": "", "subtitle": "", "folder": "", "exclude": []}
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            continue
        if (heading := _HEADING.match(line)) and not data["title"]:
            data["title"] = _clean(heading.group(1))
        elif (folder := _FOLDER.match(line)):
            data["folder"] = data["folder"] or _clean(folder.group(1))
        elif (exclude := _EXCLUDE.match(line)):
            data["exclude"] += [_clean(item).strip("/") for item in re.split(r"[,;]", exclude.group(1))
                                if _clean(item).strip("/")]
        elif _PATH.match(line) and not data["folder"]:
            data["folder"] = _clean(line)
        elif not line.startswith("#") and not data["subtitle"]:
            data["subtitle"] = _clean(line)
    data["exclude"] = list(dict.fromkeys(data["exclude"]))[:40]
    return data


def to_markdown(data: dict) -> str:
    lines = [f"# {data['title']}"] if data.get("title") else []
    lines += [data["subtitle"]] if data.get("subtitle") else []
    lines += [f"folder: {data['folder']}"] if data.get("folder") else []
    lines += [f"exclude: {', '.join(data['exclude'])}"] if data.get("exclude") else []
    return "\n".join(lines) + "\n"


def _int(value, low: int = 0) -> int:
    try:
        return max(low, int(value))
    except (TypeError, ValueError):
        return low


def _names(value) -> list[str]:
    return [_clean(item)[:80] for item in value if isinstance(item, str) and item.strip()][:200] \
        if isinstance(value, list) else []


def data(value) -> dict | None:
    """The scan's data, checked (module doc); None when it is not a map's data at all."""
    if not isinstance(value, dict) or not isinstance(value.get("files"), list):
        return None
    given = [item for item in value["files"][:MAX_FILES] if isinstance(item, dict)]
    files = []
    for item in given:
        path = str(item.get("p") or "").strip().lstrip("/")
        files.append({"p": path[:400] or "?", "l": item.get("l") if item.get("l") in LANGUAGES else "python",
                      "s": _int(item.get("s")), "n": _int(item.get("n")), "i": [], "x": _names(item.get("x")),
                      "d": _names(item.get("d")), "e": 1 if item.get("e") else 0, "a": _clean(item.get("a") or "")})
        head = _CONTROL.sub("", str(item.get("h") or ""))[:MAX_HEAD].rstrip() if isinstance(item.get("h"), str) else ""
        if head:
            files[-1]["h"] = head
    for number, item in enumerate(given):
        imports = item.get("i") if isinstance(item.get("i"), list) else []
        files[number]["i"] = sorted({index for index in imports
                                     if isinstance(index, int) and 0 <= index < len(files) and index != number})
    left = value.get("left") if isinstance(value.get("left"), dict) else {}
    return {"version": 1, "root": _clean(value.get("root") or ""), "name": _clean(value.get("name") or ""),
            "scanned": _clean(value.get("scanned") or "")[:30], "files": files,
            "left": {key: _int(left.get(key)) for key in LEFT if _int(left.get(key))}}


__all__ = ["data", "parse", "to_markdown"]
