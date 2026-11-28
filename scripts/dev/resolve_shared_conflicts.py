"""Resolve the recurring merge conflicts of the format groups in CarlEgid's shared files (keep both sides).

Function bodies split across a conflict are NOT handled: check with astcheck.py afterwards and fix by hand."""
import re
import sys
from pathlib import Path

BLOCK = re.compile(r"<<<<<<< [^\n]*\n(.*?)=======\n(.*?)>>>>>>> [^\n]*\n", re.S)
KW_ONLY = re.compile(r"KEYWORD_ONLY_TOOLS = frozenset\(\{(.*?)\}\)", re.S)


def keyword_block(ours: str, theirs: str) -> str:
    def split(side):
        head, _, tail = side.partition("\n]\n")
        return head + "\n", tail
    o_head, o_tail = split(ours)
    t_head, t_tail = split(theirs)
    names = []
    for side in (o_tail, t_tail):
        match = KW_ONLY.search(side)
        if match:
            for name in re.findall(r'"([^"]+)"', match.group(1)):
                if name not in names:
                    names.append(name)
    comment = "".join(line + "\n" for line in o_tail.splitlines() if line.startswith("#"))
    wrapped, current = [], ""
    for item in (f'"{n}"' for n in names):
        piece = (current + ", " if current else "") + item
        if len(piece) > 100 and current:
            wrapped.append(current + ",")
            current = item
        else:
            current = piece
    wrapped.append(current)
    text = ("\n" + " " * 32).join(wrapped)
    return f"{o_head}{t_head}]\n{comment}KEYWORD_ONLY_TOOLS = frozenset({{{text}}})\n"


def resolve(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    def merge(match):
        ours, theirs = match.group(1), match.group(2)
        if "KEYWORD_ONLY_TOOLS" in ours and "KEYWORD_ONLY_TOOLS" in theirs:
            return keyword_block(ours, theirs)
        if path.name == "settings.py" and theirs.lstrip().startswith("class ") and ours.lstrip().startswith("class "):
            return ours.rstrip("\n") + "\n\n\n@dataclass\n" + theirs
        if path.suffix == ".yaml" and re.match(r"^[a-z_0-9]+:", theirs) and re.match(r"^[a-z_0-9]+:", ours):
            return ours.rstrip("\n") + "\n\n" + theirs
        return ours + theirs

    new = BLOCK.sub(merge, text)
    path.write_text(new, encoding="utf-8")
    print(path, "conflicts left:", new.count("<<<<<<<"))


for name in sys.argv[1:]:
    resolve(Path(name))
