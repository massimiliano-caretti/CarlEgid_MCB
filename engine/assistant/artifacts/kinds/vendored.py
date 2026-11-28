"""
The libraries the kinds ship with their pages (vendor/, listed in vendor/VENDOR.md): React, ReactDOM, Babel
(standalone), Mermaid and the libraries a React component may import (react_libs.py: lucide-react, recharts with
react-is, lodash, papaparse, xlsx, d3, mathjs). They are pinned, kept offline and never fetched from a CDN when a page
is viewed. A new version of a library gets a new file name (the served files are cached as immutable, serving.py).

  PREFIX                     "_vendor/": where a version keeps them; a page loads them with a relative <script src>
                             (allowed by the artifact CSP as the artifact's own files)
  files(*names)              {"_vendor/<file>": bytes} to add to a rendered version. The bytes are the same at every
                             publish, so the store keeps one blob
  script_tags(*names)        the <script src> tags that load them, in the order given
  inline(html, *names)       the page with those tags replaced by the scripts themselves (a standalone .html export)
  is_vendored(path)          True for a path under PREFIX or BUILD (not a source: the kinds write it again at each
                             render)
  exported(name)             the names a library exports (vendor/exports.json, read from the bundles once with node)
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import cache
from html import escape
from pathlib import Path

VENDOR = Path(__file__).with_name("vendor")
PREFIX = "_vendor/"
BUILD = "_build/"                  # what a kind compiles at publish (react: the component), named by its sha256

FILES = {"react": "react.production.min.js", "react-dom": "react-dom.production.min.js",
         "babel": "babel.min.js", "mermaid": "mermaid.min.js",
         "react-is": "react-is-18.3.1.min.js", "lucide-react": "lucide-react-0.577.0.min.js",
         "recharts": "recharts-3.10.1.js", "lodash": "lodash-4.18.1.min.js", "papaparse": "papaparse-5.7.0.min.js",
         "xlsx": "xlsx-0.20.3.full.min.js", "d3": "d3-7.9.0.min.js", "mathjs": "mathjs-15.2.0.js"}
SHA256 = {
    "react.production.min.js": "d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd",
    "react-dom.production.min.js": "35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d",
    "babel.min.js": "a12872ea8da3d29b2a296c51bfac7c482e81419c755f2207a49ad9b77200f4ea",
    "mermaid.min.js": "a43bc1afd446f9c4cc66ac5dd45d02e8d65e26fc5344ec0ef787f88d6ddb6f9e",
    "react-is-18.3.1.min.js": "750a6877c8377a677d676448e67ab7e331a7c0844fa579286f7def02f8e2dab6",
    "lucide-react-0.577.0.min.js": "6c2e34e517072603f1133cf79383063d3c5ed98fbfb4f809a6ccc3c17df8fbe5",
    "recharts-3.10.1.js": "2578de28c2eb9259c1d86b68102283eb57d59a1d02f6d5d1cdb9846a9fc4d721",
    "lodash-4.18.1.min.js": "a8d7e6291ad80256f976ace90824a71018d2f706992c9107b20bdced97bee27b",
    "papaparse-5.7.0.min.js": "4d5d2d6e3282b66aafaa5e6de8ca3ae06f8d3440111ae99c6a30f6c00cfac33e",
    "xlsx-0.20.3.full.min.js": "cc015130aa8521e7f088f88898eba949ccdcbfb38df0bd129b44b7273c3a6f41",
    "d3-7.9.0.min.js": "f2094bbf6141b359722c4fe454eb6c4b0f0e42cc10cc7af921fc158fceb86539",
    "mathjs-15.2.0.js": "b4de1e31da7797c3daaf7b8dae3b1d8bb0a7296c9cc8590f9359ac0250f8ddd6",
}


@cache
def data(name: str) -> bytes:
    """A library's bytes, read once and checked against its pinned sha256 (a changed file is refused)."""
    filename = FILES[name]
    content = (VENDOR / filename).read_bytes()
    if hashlib.sha256(content).hexdigest() != SHA256[filename]:
        raise ValueError(f"the vendored {filename} does not match its pinned sha256 (vendor/VENDOR.md)")
    return content


def path_of(name: str) -> str:
    return PREFIX + FILES[name]


def files(*names: str) -> dict[str, bytes]:
    return {path_of(name): data(name) for name in names}


def script_tags(*names: str) -> str:
    return "".join(f'<script src="{escape(path_of(name))}"></script>\n' for name in names)


def inline(html: str, *names: str) -> str:
    """The page with each library's <script src> replaced by its code (`</script` written as `<\\/script`)."""
    for name in names:
        code = re.sub(r"</(script)", r"<\\/\1", data(name).decode("utf-8"), flags=re.IGNORECASE)
        html = html.replace(f'<script src="{escape(path_of(name))}"></script>', "<script>" + code + "</script>", 1)
    return html


def is_vendored(path: str) -> bool:
    return path.startswith((PREFIX, BUILD))


@cache
def _exports() -> dict[str, frozenset[str]]:
    listed = json.loads((VENDOR / "exports.json").read_text(encoding="utf-8"))
    return {name: frozenset(names) for name, names in listed.items()}


def exported(name: str) -> frozenset[str]:
    """The names library `name` exports (empty when not listed: nothing is checked)."""
    return _exports().get(name, frozenset())
