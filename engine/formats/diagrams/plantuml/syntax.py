"""PlantUML syntax shared by reading and writing: keywords, line patterns, the body and the diagram kind."""

from __future__ import annotations

import re

from engine.formats.diagrams.model import DiagramError, check_source


PARTICIPANT_WORDS = ("participant", "actor", "boundary", "control", "entity", "database", "collections", "queue")
CLASS_WORDS = ("abstract class", "abstract", "class", "interface", "enum", "annotation", "entity", "protocol",
               "struct", "exception", "metaclass", "stereotype")
ACTIVITY_LINE = re.compile(r"^(start|stop|:[^:]*;|if\s*\(.*\)\s*then.*|while\s*\(.*\).*|repeat|repeat\s+while.*|fork|"
                           r"endif|endwhile.*)$", re.IGNORECASE)
SEQUENCE_ARROW = re.compile(r"^(\"[^\"]+\"|[\w.]+|\[|\?)\s*(<?-{1,2}(?:\[[^\]]*\])?(?:>>|>|\\\\|//|\\|/|x|o)?|"
                            r"(?:x|o|<<|<|\\\\|//|\\|/)?-{1,2}(?:\[[^\]]*\])?>?)\s*(\"[^\"]+\"|[\w.]+|\]|\?)"
                            r"\s*(?::\s*(.*))?$")
CLASS_RELATION = re.compile(r"^(\"[^\"]+\"|[\w.:]+)\s*(?:\"([^\"]*)\")?\s*(<\||\*|o|<|\^|#|x|\+)?(-+|\.+)"
                            r"(?:\[[^\]]*\])?(?:(?:up|down|left|right|u|d|l|r)-+)?(\|>|\*|o|>|\^|#|x|\+)?\s*"
                            r"(?:\"([^\"]*)\")?\s*(\"[^\"]+\"|[\w.:]+)\s*(?::\s*(.*))?$")
CLASS_ENDS = {"<|": "triangle", "|>": "triangle", "^": "triangle", "*": "diamond", "o": "odiamond", "<": "arrow",
              ">": "arrow", "#": "none", "x": "cross", "+": "circle"}
HEAD_OUT = {"triangle": ("<|", "|>"), "diamond": ("*", "*"), "odiamond": ("o", "o"), "arrow": ("<", ">"),
            "open": ("<", ">"), "cross": ("x", "x"), "circle": ("+", "+")}
MAX_LINE_CHARS = 8000          # a longer line is not PlantUML anyone writes; the line regexes would backtrack on it
KEEP_LINE = re.compile(r"^\s*(!|skinparam\b|hide\b|show\b|left to right direction|top to bottom direction|"
                       r"scale\b|autonumber\b)", re.IGNORECASE)


def looks_like_plantuml(text: str) -> bool:
    return bool(re.search(r"^\s*@start(uml|mindmap|wbs|gantt)\b", text[:4096], re.MULTILINE | re.IGNORECASE))


def _unquote(text: str) -> str:
    text = (text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    return text.replace("\\n", "\n")


def _body(text: str) -> list[str]:
    check_source(text, "PlantUML source")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if re.match(r"\s*@start", line, re.IGNORECASE)), -1)
    if start >= 0 and not re.match(r"\s*@startuml\b", lines[start], re.IGNORECASE):
        word = lines[start].strip().split()[0]
        raise DiagramError(f"PlantUML {word} diagrams are not supported (sequence, class, activity, A --> B)")
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*@enduml", lines[i], re.IGNORECASE)),
               len(lines))
    body, in_comment = [], False
    for line in lines[start + 1:end]:
        stripped = line.strip()
        if in_comment:
            in_comment = "'/" not in stripped
            continue
        if stripped.startswith("/'"):
            in_comment = "'/" not in stripped[2:]
            continue
        if stripped.startswith("'"):
            continue
        body.append(stripped if len(stripped) <= MAX_LINE_CHARS else "\x00long")
    return body


def _kind(body: list[str]) -> str:
    if any(ACTIVITY_LINE.match(line) for line in body if line):
        return "activity"
    for line in body:
        lowered = line.lower()
        if any(lowered.startswith(word + " ") for word in CLASS_WORDS if word != "entity") or \
                re.search(r"<\|--|--\|>|\*--|--\*|o--|--o|\.\.\|>|<\|\.\.", line):
            return "class"
    if any(re.match(r"^(participant|boundary|control|collections)\s", line, re.IGNORECASE) for line in body):
        return "sequence"
    # elements only description diagrams have (actor / database / queue are shared with sequence diagrams)
    if any(re.match(r"^(rectangle|component|usecase|node|cloud|package|folder|frame|artifact|storage|card|agent|"
                    r"file|hexagon|person|label|circle|stack|process)\s|^[\[(]|^:[^:]+:\s*[-.]", line, re.IGNORECASE)
           for line in body):
        return "description"
    if any(re.match(r"^(actor|database|queue)\s", line, re.IGNORECASE) for line in body):
        return "sequence"
    if any(re.match(r"^(alt|loop|opt|par|group|critical|break)\b", line, re.IGNORECASE) for line in body):
        return "sequence"
    if any(re.search(r"\s-+>\s", line) for line in body) and not any("-->" in line for line in body):
        return "sequence"
    return "description"
