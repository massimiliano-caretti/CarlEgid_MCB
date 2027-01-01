"""
The empty artifacts of the kinds whose modules do not carry their own blank (document, slides, spreadsheet and
whiteboard do: Kind.blank), and of a plain page. kinds.blank(name, title, language) answers for every kind.

  BLANKS     {kind: blank(title, language) -> {path: text}}: the source files of an empty artifact, valid for the
             kind; its sample words (a chart's labels) in the interface language (engine.core.i18n.localized)
"""

from __future__ import annotations

import json
from html import escape

from engine.core.i18n import localized, msg


def _title(title: str, fallback: str = "Untitled") -> str:
    return title.strip() or fallback


def page(title: str = "", language: str = "") -> dict[str, str]:
    name = escape(_title(title))
    return {"index.html": (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                           f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{name}</title>\n'
                           "<style>body { font: 16px/1.6 system-ui, sans-serif; margin: 0; padding: 2rem 16px; "
                           "max-width: 46rem; margin-inline: auto; }</style>\n</head>\n"
                           f"<body>\n<h1>{name}</h1>\n</body>\n</html>\n")}


def dashboard(title: str = "", language: str = "") -> dict[str, str]:
    name, values, data, label, value = (localized(text, language) for text in (
        msg("Dashboard"), msg("Values"), msg("Data"), msg("Label"), msg("Value")))
    spec = {"title": _title(title, name), "charts": [
        {"type": "bar", "title": values, "data": "data.csv", "x": label, "y": value},
        {"type": "table", "title": data, "data": "data.csv"}]}
    return {"dashboard.json": json.dumps(spec, indent=2, ensure_ascii=False),
            "data.csv": f"{label},{value}\nA,3\nB,5\nC,2\n"}


def design(title: str = "", language: str = "") -> dict[str, str]:
    return {"design.json": json.dumps({"width": 1200, "height": 800, "background": "#ffffff", "shapes": []})}


def react(title: str = "", language: str = "") -> dict[str, str]:
    name = json.dumps(_title(title))
    return {"App.jsx": ("import { useState } from \"react\";\n\nexport default function App() {\n"
                        "  const [count, setCount] = useState(0);\n  return (\n"
                        "    <main style={{ fontFamily: \"system-ui\", padding: 32 }}>\n"
                        f"      <h1>{{{name}}}</h1>\n"
                        "      <button onClick={() => setCount(count + 1)}>Clicked {count} times</button>\n"
                        "    </main>\n  );\n}\n")}


def mermaid(title: str = "", language: str = "") -> dict[str, str]:
    return {"diagram.mmd": "flowchart LR\n  A[Start] --> B[Next step]\n"}


def svg(title: str = "", language: str = "") -> dict[str, str]:
    return {"image.svg": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500" width="800" height="500">'
                          '<rect width="800" height="500" fill="#ffffff"/></svg>\n')}


def code(title: str = "", language: str = "") -> dict[str, str]:
    return {"snippet.txt": ""}


BLANKS = {"page": page, "dashboard": dashboard, "design": design, "react": react, "mermaid": mermaid, "svg": svg,
          "code": code}
