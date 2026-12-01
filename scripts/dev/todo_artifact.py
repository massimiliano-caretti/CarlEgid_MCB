"""
The owner's "What is left" page built offline (engine/assistant/artifacts/todo_page.py): TODO_LIST.md read the way the
engine reads it, written as the tracker artifact's data and its rendered page, to look at without the engine.

    python scripts/dev/todo_artifact.py [--out DIR] [--language it] [--check] [path]

  --out DIR      writes DIR/tracker.json and DIR/index.html (the page, as the artifact shows it); nothing else is written
  --language xx  the title and the one-line summary in that interface language (the items stay as written)
  --check        exit 1 when the items read are not the ones scripts/dev/todo_renumber.py numbers (same numbers, same
                 marks, same order): an item the page would miss or misread

In CarlEgid the page is published by the owner from the artifacts page: + > What is left in CarlEgid (POST
/api/artifact-todo), one artifact with a new version each time the list changed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

STATUS = {"⬜": "open", "⚠️": "verify", "❓": "waiting", "🚫": "hold"}


def _renumber():
    spec = importlib.util.spec_from_file_location("todo_renumber", ROOT / "scripts" / "dev" / "todo_renumber.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mismatches(text: str, data: dict) -> list[str]:
    """The differences between the page's items and todo_renumber.py's numbered items ([] when they agree)."""
    expected = [(number, STATUS[mark]) for kind, number, mark in _renumber().renumber(text.split("\n"))[1]
                if kind == "item"]
    found = [(item["number"], item["status"]) for item in data["items"]]
    if expected == found:
        return []
    extra, missing = sorted(set(found) - set(expected)), sorted(set(expected) - set(found))
    return [f"{len(found)} items read, {len(expected)} numbered"] + [f"not numbered: {pair}" for pair in extra[:10]] \
        + [f"missed: {pair}" for pair in missing[:10]]


def main(argv: list[str]) -> int:
    from engine.assistant.artifacts import kinds, todo_page
    from engine.core.i18n import localized, msg

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("path", nargs="?", default=str(todo_page.TODO_FILE))
    parser.add_argument("--out", default="")
    parser.add_argument("--language", default="")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = Path(args.path).read_text(encoding="utf-8")
    data = todo_page.todo_data(text)
    data["title"] = localized(msg("What is left in CarlEgid"), args.language)
    data["summary"] = localized(msg("Every open item of TODO_LIST.md ({count}), with its number and order in the file.",
                                    count=len(data["items"])), args.language)
    counts: dict[str, int] = {}
    for item in data["items"]:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    print(f"{args.path}: {len(data['items'])} open items {counts}, {len(data['notes'])} notes")
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        body = json.dumps(data, ensure_ascii=False, indent=1)
        (out / todo_page.ENTRY).write_text(body, encoding="utf-8")
        files = kinds.render(todo_page.KIND, {todo_page.ENTRY: body}, data["title"])
        (out / "index.html").write_bytes(files["index.html"])
        print(f"written {out / todo_page.ENTRY} and {out / 'index.html'}")
    if args.check:
        problems = mismatches(text, data)
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
