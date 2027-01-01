"""
The board kind's data (kanban): its simple source, the forgiving reader of a JSON one, and the state the page keeps.

  kanban.md   '# Title', an optional plain line under it, then '## Column' headings with one '- card' line each,
              a card may end with '#tag' words and '@date' (its due date: 2027-01-15, 15/01/2027, 15 gennaio 2027).
              Forgiven: '*', '+', '•', numbers or no bullet at all, 'Column:' instead of '## Column', a line
              'columns: To do, Doing, Done' that names empty columns, '- [ ]' / '- [x]' checkboxes (with no column
              they go to "To do" / "Done"), no columns at all (the default three: To do, In progress, Done).
              Under a card, indented deeper: '> text' lines are its description (Markdown), '- [ ] item' / '- [x] item'
              its checklist
  parse(text)       {"title", "subtitle", "columns": [{"id", "title", "cards": [{"id", "text", "tags", "due"}]}]}
  normalize(value)  the same from JSON: {"columns": [{"title" | "name", "cards" | "items" | "tasks"}]}, a dict
                    {column: [cards]}, cards as text or {"text" | "title", "tags", "due"}
  to_markdown(data) the data written back as kanban.md (parse(to_markdown(d)) == d)
  card(text)        {"text", "tags", "due"} of one card line ('Book the venue #events @2027-03-01')
  merge(stored, source) / live(data, stored)   the board as its viewers left it (the page's own merge), for exports

The state (the page keeps it in the artifact's db, collection "board", document "state", and artifact_data may
write it): {"columns": [{"id", "title", "wip": the column's limit of cards (optional), "cards": [{"id", "text",
"tags": [...], "due": "YYYY-MM-DD" or text, and when set "desc" (Markdown), "checklist": [{"text", "done"}],
"comments": [{"text", "at"}], "archived": true}]}],
"sig", "gone": [ids], "goneCols": [column ids deleted on the page], "arranged": true once columns were added, moved
or deleted on the page}; a column renamed on the page has "renamed": true. Card ids: "s" + a hash of the text for the cards of the source, "u" + a random part for the
cards added on the page; "gone" lists the source's cards deleted on the page (so they do not come back). sig is the
source's signature: when it differs (a new version was published) the page merges by id (source cards no longer in
it removed, new ones added, the rest left where the viewers put them), and a state with no sig is shown as it is.
"""

from __future__ import annotations

import hashlib
import json
import re

from engine.assistant.artifacts.kinds.timeline_dates import when

MAX_COLUMNS = 12
MAX_CARDS = 300
MAX_TEXT = 280
MAX_DESC = 5000
MAX_ITEMS = 50
MAX_ITEM = 200
MAX_COMMENTS = 100
MAX_COMMENT = 2000
MAX_WIP = 99
EXTRAS = ("desc", "checklist", "comments", "archived")          # a card's optional parts, kept only when set
DEFAULT_COLUMNS = (("todo", "To do"), ("doing", "In progress"), ("done", "Done"))
_BULLET = re.compile(r"^(?:[-*+•·▪◦‣–—]|\d{1,3}[.)])\s+")
_BOX = re.compile(r"^\[( |x|X|✓|✔|-)?\]\s*")
_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_COLUMNS = re.compile(r"^(?:columns|colonne|colonnes|columnas|colunas|spalten|kolommen|kolumny)\s*:\s*(.+)$", re.I)
_TAG = re.compile(r"(?<![\w&#])#([^\W\d][\w-]{0,30})")
_AT = re.compile(r"(?<!\S)@(\S+)")
_MARKS = re.compile(r"\*\*|__|`")
_UNDER = re.compile(r"^(\s+)(?:>\s?(.*)|[-*+]\s+\[( |x|X)\]\s+(.+))$")


def _text(value, limit: int = MAX_TEXT) -> str:
    return " ".join(_MARKS.sub("", str(value)).split())[:limit] if value is not None else ""


def slug(text: str) -> str:
    return re.sub(r"\W+", "-", str(text).lower()).strip("-")[:30]


def _iso(text: str) -> str:
    found = when(text)
    if found and found[1] is None and found[0]["m"] and found[0]["d"]:
        point = found[0]
        return f"{point['y']:04d}-{point['m']:02d}-{point['d']:02d}"
    return ""


def _due(line: str) -> tuple[str, str]:
    """(the line without its '@date', the due date: ISO when it reads as a day, else as written)."""
    found = _AT.search(line)
    if not found:
        return line, ""
    words = line[found.start() + 1:].split()
    for size in (3, 2, 1):                                   # '@15 gennaio 2027', '@15 gen', '@2027-01-15'
        if len(words) >= size and (iso := _iso(" ".join(words[:size]))):
            rest = line[:found.start()] + " " + " ".join(words[size:])
            return rest, iso
    return line[:found.start()] + line[found.end():], words[0].strip(".,;")


def card(text: str) -> dict:
    line, due = _due(str(text))
    tags = list(dict.fromkeys(tag.lower() for tag in _TAG.findall(line)))
    line = _TAG.sub("", line)
    return {"text": _text(line).strip(" -–:;,"), "tags": tags[:8], "due": due[:30]}


def card_id(text: str, taken: set[str]) -> str:
    stem = "s" + hashlib.sha1(text.lower().encode("utf-8")).hexdigest()[:8]
    name, count = stem, 1
    while name in taken:
        count += 1
        name = f"{stem}-{count}"
    taken.add(name)
    return name


def _column(title: str, columns: list[dict]) -> dict:
    title = _text(title, 60).rstrip(":").strip() or f"Column {len(columns) + 1}"
    found = next((column for column in columns if column["title"].lower() == title.lower()), None)
    if found:
        return found
    usual = {label.lower(): name for name, label in DEFAULT_COLUMNS}
    name, known = usual.get(title.lower()) or slug(title) or f"c{len(columns) + 1}", {column["id"] for column in columns}
    while name in known:
        name += "-2"
    column = {"id": name, "title": title, "cards": []}
    columns.append(column)
    return column


def finish(data: dict, loose: list[tuple[str, bool]]) -> dict:
    """Cards with no column placed (the default columns made when there are none), ids given, sizes capped."""
    columns = data["columns"]
    if not columns:
        columns.extend({"id": name, "title": title, "cards": []} for name, title in DEFAULT_COLUMNS)
        for text, done in reversed(loose):
            columns[2 if done else 0]["cards"].insert(0, card(text))
    else:
        columns[0]["cards"][:0] = [card(text) for text, _ in loose]
    del columns[MAX_COLUMNS:]
    taken: set[str] = set()
    left = MAX_CARDS
    for column in columns:
        column["cards"] = [item for item in column["cards"] if item["text"]][:max(left, 0)]
        left -= len(column["cards"])
        column["cards"] = [{"id": card_id(item["text"], taken), "text": item["text"], "tags": item["tags"],
                            "due": item["due"], **extras(item)} for item in column["cards"]]
    return data


def extras(item: dict) -> dict:
    """A card's optional parts (description, checklist, comments, archived) cleaned, only those that are set."""
    out: dict = {}
    desc = _str(item.get("desc"), MAX_DESC).strip()
    if desc:
        out["desc"] = desc
    checklist = [{"text": _str(entry.get("text"), MAX_ITEM).strip(), "done": entry.get("done") is True}
                 for entry in (item.get("checklist") if isinstance(item.get("checklist"), list) else [])[:MAX_ITEMS]
                 if isinstance(entry, dict) and _str(entry.get("text"), MAX_ITEM).strip()]
    if checklist:
        out["checklist"] = checklist
    comments = [{"text": _str(entry.get("text"), MAX_COMMENT).strip(), "at": _str(entry.get("at"), 40)}
                for entry in (item.get("comments") if isinstance(item.get("comments"), list) else [])[-MAX_COMMENTS:]
                if isinstance(entry, dict) and _str(entry.get("text"), MAX_COMMENT).strip()]
    if comments:
        out["comments"] = comments
    if item.get("archived") is True:
        out["archived"] = True
    return out


def _under(raw: str, current: dict | None, indent: int) -> bool:
    """An indented '> description' or '- [ ] checklist' line of the card above it: added to it, True."""
    found = _UNDER.match(raw)
    if not found or current is None or not current["cards"] or len(found.group(1)) <= indent:
        return False
    item = current["cards"][-1]
    if found.group(4) is not None:
        item.setdefault("checklist", []).append({"text": found.group(4).strip()[:MAX_ITEM], "done": found.group(3) != " "})
    else:
        item["desc"] = (item.get("desc", "") + "\n" + (found.group(2) or "")).strip("\n")[:MAX_DESC]
    return True


def parse(text: str) -> dict:
    data: dict = {"title": "", "subtitle": "", "columns": []}
    current: dict | None = None
    loose: list[tuple[str, bool]] = []
    indent = -1                                          # the indentation of the last card line (-1: no card above)
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            continue
        if indent >= 0 and _under(raw, current, indent):
            continue
        indent = -1
        heading = _HEADING.match(line) if not _TAG.match(line) else None
        named = _COLUMNS.match(line)
        if heading and len(heading.group(1)) == 1 and not data["title"] and not data["columns"]:
            data["title"] = _text(heading.group(2), 120)
        elif heading:
            current = _column(heading.group(2), data["columns"])
        elif named:
            for title in re.split(r"\s*[,;|]\s*", named.group(1)):
                if title.strip():
                    _column(title, data["columns"])
        else:
            bullet = _BULLET.match(line)
            body = _BULLET.sub("", line)
            box = _BOX.match(body)
            body = _BOX.sub("", body).strip()
            plain = not bullet and not box
            if plain and (body.endswith(":") or re.fullmatch(r"\*\*[^*]+\*\*:?", body)) and len(body) <= 60:
                current = _column(body.strip("*: "), data["columns"])
            elif plain and data["title"] and current is None and not loose and not data["subtitle"] \
                    and not data["columns"]:
                data["subtitle"] = _text(body, 200)
            elif current is not None:
                current["cards"].append(card(body))
                indent = len(raw) - len(raw.lstrip())
            else:
                loose.append((body, bool(box and box.group(1) and box.group(1) not in (" ", "-"))))
    return finish(data, loose)


def normalize(value) -> dict:
    """The data of a JSON source: a board, a list of columns or a {column: [cards]} dict."""
    given = value if isinstance(value, dict) else {"columns": value if isinstance(value, list) else []}
    data: dict = {"title": _text(given.get("title") or given.get("name") or "", 120),
                  "subtitle": _text(given.get("subtitle") or given.get("description") or "", 200), "columns": []}
    columns = given.get("columns") or given.get("lists") or given.get("lanes")
    if columns is None:
        columns = {key: items for key, items in given.items() if isinstance(items, list)}
    if isinstance(columns, dict):
        columns = [{"title": key, "cards": items} for key, items in columns.items()]
    for item in columns if isinstance(columns, list) else []:
        if not isinstance(item, dict):
            continue
        column = _column(str(item.get("title") or item.get("name") or ""), data["columns"])
        for entry in item.get("cards") or item.get("items") or item.get("tasks") or []:
            if isinstance(entry, dict):
                found = card(str(entry.get("text") or entry.get("title") or entry.get("name") or ""))
                tags = entry.get("tags") if isinstance(entry.get("tags"), list) else []
                found["tags"] = list(dict.fromkeys(found["tags"] + [str(tag).lstrip("#").lower() for tag in tags]))[:8]
                due = str(entry.get("due") or entry.get("date") or "")
                found["due"] = (_iso(due) or due)[:30] if due else found["due"]
            else:
                found = card(str(entry))
            column["cards"].append(found)
    return finish(data, [])


def card_line(item: dict) -> str:
    return " ".join([item["text"]] + [f"#{tag}" for tag in item["tags"]] + ([f"@{item['due']}"] if item["due"] else []))


def _card_lines(item: dict) -> list[str]:
    """A card, then its description ('  > ...') and checklist ('  - [x] ...') indented under it."""
    lines = [f"- {card_line(item)}"]
    lines += [f"  > {line}".rstrip() for line in item.get("desc", "").split("\n")] if item.get("desc") else []
    lines += [f"  - [{'x' if entry['done'] else ' '}] {entry['text']}" for entry in item.get("checklist", [])]
    return lines


def to_markdown(data: dict) -> str:
    """kanban.md of the board (archived cards and comments stay in the board's state and its .json / .csv)."""
    lines = [f"# {data['title']}"] if data["title"] else []
    lines += [data["subtitle"]] if data["subtitle"] else []
    for column in data["columns"]:
        lines += ["", f"## {column['title']}"]
        for item in column["cards"]:
            if not item.get("archived"):
                lines += _card_lines(item)
    return "\n".join(lines).strip() + "\n"


def signature(data: dict) -> str:
    return hashlib.sha256(json.dumps(data["columns"], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]


# ----- the state kept in the db (the same rules as assets/kanban_state.js clean and merge) ---------------------------

def _ids(value, limit: int) -> list[str]:
    return [item for item in value if isinstance(item, str)][:limit] if isinstance(value, list) else []


def _str(value, limit: int) -> str:
    return "" if value is None else str(value)[:limit]


def clean(state) -> dict:
    """A state read from the db made safe to use: lists, strings, sizes capped (kanban_state.js clean)."""
    state = state if isinstance(state, dict) else {}
    out: dict = {"columns": [], "sig": state["sig"] if isinstance(state.get("sig"), str) else None,
                 "gone": _ids(state.get("gone"), MAX_CARDS), "goneCols": _ids(state.get("goneCols"), 50),
                 "arranged": state.get("arranged") is True}
    seen: set[str] = set()
    left = MAX_CARDS
    columns = state.get("columns") if isinstance(state.get("columns"), list) else []
    for n, column in enumerate(columns[:MAX_COLUMNS]):
        if not isinstance(column, dict):
            continue
        cid = _str(column.get("id") or f"c{n + 1}", 40)
        while "col:" + cid in seen:
            cid += "-2"
        seen.add("col:" + cid)
        cards = []
        for item in column.get("cards") if isinstance(column.get("cards"), list) else []:
            if not item or left <= 0:
                continue
            item = {"text": item} if isinstance(item, str) else item if isinstance(item, dict) else {}
            text = _str(item.get("text") or item.get("title"), MAX_TEXT).strip()
            if not text:
                continue
            ident = _str(item.get("id"), 40) or "u" + hashlib.sha1(f"{cid}:{len(cards)}:{text}".encode()).hexdigest()[:10]
            while ident in seen:
                ident += "-2"
            seen.add(ident)
            left -= 1
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            cards.append({"id": ident, "text": text, "due": _str(item.get("due"), 30),
                          "tags": [tag for tag in (_str(tag, 32).lstrip("#") for tag in tags[:8]) if tag],
                          **extras(item)})
        made = {"id": cid, "title": _str(column.get("title") or column.get("name"), 60) or "…",
                "renamed": column.get("renamed") is True, "cards": cards}
        wip = column.get("wip")
        if isinstance(wip, int) and not isinstance(wip, bool) and 0 < wip <= MAX_WIP:
            made["wip"] = wip
        out["columns"].append(made)
    return out


def merge(stored, source: dict) -> dict:
    """The board to show for the stored state and the source's {"columns", "sig"} (kanban_state.js merge): the stored
    one when made from this source (or with no sig); else the stored one with the source's changes brought in by
    card and column id. Columns carry "renamed"; the result has "gone", "goneCols" and "arranged" too."""
    if not isinstance(stored, dict) or not isinstance(stored.get("columns"), list):
        return json.loads(json.dumps(source))
    kept = clean(stored)
    if kept["sig"] is None or kept["sig"] == source.get("sig"):
        return kept
    in_source = {item["id"]: (c, i, item) for c, column in enumerate(source["columns"])
                 for i, item in enumerate(column["cards"])}
    by_id = {column["id"]: column for column in kept["columns"]}
    from_source = {column["id"]: column for column in source["columns"]}
    gone_cols = kept["goneCols"]

    def joined(column: dict, old: dict | None) -> dict:
        renamed = bool(old and old["renamed"])
        joined = {"id": column["id"], "title": old["title"] if renamed else column["title"], "renamed": renamed,
                  "cards": old["cards"] if old else []}
        if old and old.get("wip"):
            joined["wip"] = old["wip"]
        return joined

    if kept["arranged"]:
        columns = [joined(from_source[old["id"]], old) if old["id"] in from_source else old for old in kept["columns"]]
        for i, column in enumerate(source["columns"]):
            if column["id"] not in by_id and column["id"] not in gone_cols:
                columns.insert(min(i, len(columns)), joined(column, None))
    else:
        columns = [joined(column, by_id.pop(column["id"], None)) for column in source["columns"]
                   if column["id"] not in gone_cols]
        columns += list(by_id.values())
    gone = [ident for ident in kept["gone"] if ident in in_source]
    present: set[str] = set()
    for column in columns:
        column["cards"] = [item for item in column["cards"] if not (item["id"][:1] == "s" and item["id"] not in in_source)]
        present.update(item["id"] for item in column["cards"])
    homes = {column["id"]: column for column in columns}
    for ident, (c, i, item) in in_source.items():
        target = homes.get(source["columns"][c]["id"])
        if ident in present or ident in gone or target is None:
            continue
        target["cards"].insert(min(i, len(target["cards"])), json.loads(json.dumps(item)))
    return {"columns": columns, "sig": source.get("sig"), "gone": gone, "arranged": kept["arranged"],
            "goneCols": [ident for ident in gone_cols if ident in from_source]}


def live(data: dict, stored) -> dict:
    """`data` (parse / normalize) with its columns as the page shows them for the db's stored state."""
    merged = merge(stored, {"columns": data["columns"], "sig": signature(data)})
    columns = [{"id": column["id"], "title": column["title"], **({"wip": column["wip"]} if column.get("wip") else {}),
                "cards": [{"id": item["id"], "text": item["text"], "tags": list(item["tags"]), "due": item["due"],
                           **extras(item)} for item in column["cards"]]} for column in merged["columns"]]
    return {**data, "columns": columns}
