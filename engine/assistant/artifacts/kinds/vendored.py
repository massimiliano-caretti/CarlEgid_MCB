"""
The libraries the kinds ship with their pages (vendor/, listed in vendor/VENDOR.md): React, ReactDOM, Babel
(standalone), Mermaid, the libraries a React component may import (react_libs.py: lucide-react, recharts with
react-is, lodash, papaparse, xlsx, d3, mathjs; three.js, Chart.js, framer-motion, clsx, tailwind-merge,
class-variance-authority, date-fns, react-day-picker, sonner, embla-carousel-react, cmdk, react-hook-form, vaul,
input-otp and react-resizable-panels, those with no browser build bundled and minified by
scripts/dev/vendor_react_libs/build.py) and the notebook kind's marked, DOMPurify, KaTeX and CodeMirror 6 (built by
scripts/dev/vendor_codemirror/build.sh). They are pinned, kept offline and never fetched from a CDN when a page is
viewed. A new version of a library gets a new file name (the served files are cached as immutable, serving.py).

  PREFIX                     "_vendor/": where a version keeps them; a page loads them with a relative <script src>
                             (allowed by the artifact CSP as the artifact's own files). A kind's shared page code
                             sits there too (kind_code.py: carlegid-<kind>.<sha>.js / .css)
  files(*names)              {"_vendor/<file>": bytes} to add to a rendered version. The bytes are the same at every
                             publish, so the store keeps one blob
  script_tags(*names)        the <script src> tags that load them, in the order given
  inline(html, *names)       the page with those tags replaced by the scripts themselves (a standalone .html export)
  is_vendored(path)          True for a path under PREFIX or BUILD (not a source: the kinds write it again at each
                             render)
  exported(name)             the names a library exports (vendor/exports.json, read from the bundles once with node)
  katex_files(), katex_style()   KaTeX's fonts under PREFIX and its style sheet naming them (the notebook kind)
  style(name)                a vendored style sheet as text, to inline in a page (react-day-picker's)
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
         "xlsx": "xlsx-0.20.3.full.min.js", "d3": "d3-7.9.0.min.js", "mathjs": "mathjs-15.2.0.js",
         # the notebook kind (CodiCEBook): Markdown, its sanitiser and the mathematics (copies of interface/vendor/)
         "marked": "marked-12.0.2.min.js", "dompurify": "purify-3.1.6.min.js", "katex": "katex-0.16.11.min.js",
         # its cell editor: CodeMirror 6, built (not downloaded) by scripts/dev/vendor_codemirror/build.sh
         "codemirror": "codemirror-6.44.2.min.js",
         # the React libraries of 2026-12-16 (VENDOR.md "AP-5"): COPIED browser builds or BUNDLED by
         # scripts/dev/vendor_react_libs/build.py from the npm tarballs (and minified by esbuild, a build tool only)
         "three": "three-0.187.0.min.js", "three-orbit-controls": "three-orbit-controls-0.187.0.min.js",
         "chart.js": "chart-4.6.2.umd.min.js", "framer-motion": "framer-motion-14.14.0.min.js",
         "clsx": "clsx-2.1.1.min.js", "tailwind-merge": "tailwind-merge-3.7.3.min.js",
         "class-variance-authority": "class-variance-authority-0.7.1.min.js", "date-fns": "date-fns-4.4.0.min.js",
         "react-day-picker": "react-day-picker-10.0.2.min.js", "react-day-picker-css": "react-day-picker-10.0.2.css",
         "sonner": "sonner-2.0.8.min.js", "embla-carousel-react": "embla-carousel-react-8.6.0.umd.js",
         "cmdk": "cmdk-1.1.1.min.js", "react-hook-form": "react-hook-form-7.92.0.umd.js", "vaul": "vaul-1.1.2.min.js",
         "input-otp": "input-otp-1.5.0.min.js", "react-resizable-panels": "react-resizable-panels-4.27.0.min.js"}
# KaTeX's style sheet and fonts, beside its script (the style sheet names the fonts by a relative address)
KATEX_DIR = "katex-0.16.11"
KATEX_STYLE = f"{KATEX_DIR}/katex.min.css"
KATEX_FONTS = tuple(f"{KATEX_DIR}/fonts/KaTeX_{face}.woff2" for face in (
    "AMS-Regular", "Caligraphic-Bold", "Caligraphic-Regular", "Fraktur-Bold", "Fraktur-Regular", "Main-Bold",
    "Main-BoldItalic", "Main-Italic", "Main-Regular", "Math-BoldItalic", "Math-Italic", "SansSerif-Bold",
    "SansSerif-Italic", "SansSerif-Regular", "Script-Regular", "Size1-Regular", "Size2-Regular", "Size3-Regular",
    "Size4-Regular", "Typewriter-Regular"))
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
    "marked-12.0.2.min.js": "15fabce5b65898b32b03f5ed25e9f891a729ad4c0d6d877110a7744aa847a894",
    "purify-3.1.6.min.js": "c0845096a7c4a6741f362ac506c94c1c7d27dc603bcc1bf64a587f76f2dbe3a1",
    "katex-0.16.11.min.js": "e6bfe5deebd4c7ccd272055bab63bd3ab2c73b907b6e6a22d352740a81381fd4",
    "codemirror-6.44.2.min.js": "3cf243fef2c22ea905fb6fcd294b154c7b2a469dc34d5b84155900db5c38e774",
    "three-0.187.0.min.js": "1a9715bc79a61f61685686c9c402a667709f2f34cdab1198e83e7fb8689ced7a",
    "three-orbit-controls-0.187.0.min.js": "17d00af28e5c9675e2c65d0f0ea49b2b18f75384598797892e3fb031b3b59896",
    "chart-4.6.2.umd.min.js": "3f288f4f26882c26b58931fb586a9b4f30370b5de38d69dc005b0bd05b08e113",
    "framer-motion-14.14.0.min.js": "1a9c48a6075d03b990844ef2d8170cb51b7464fe011d2595ccb6c6554e34d1c1",
    "clsx-2.1.1.min.js": "232113196916be666253d1565e76e6924d82e4309bb877f0e44c07c73c32e665",
    "tailwind-merge-3.7.3.min.js": "9be43d337e163b96492239d96df77558fadd6a7435457ca624f2964a8d1d28e1",
    "class-variance-authority-0.7.1.min.js": "1b3df2c334ea245752d9f5930650c6e5e084b50eb548ddde73004a9684032699",
    "date-fns-4.4.0.min.js": "4089aa51b89e1fec3cb55ae329f1f47db33226ff654c7c369c5b11e155ba3b96",
    "react-day-picker-10.0.2.min.js": "6287baa0e52820d651f920f8deb62a9fa10563aa0bdd946034a355b23655983a",
    "react-day-picker-10.0.2.css": "996ebdae962c70f68f1f8dfec7651485f4a5b0faff0814f344da5036a5837a98",
    "sonner-2.0.8.min.js": "dfd50dea1d566b6f9b797f061e532c4803129db1c1873ec19a03e7f7a3b66875",
    "embla-carousel-react-8.6.0.umd.js": "9055b1a034a49f50c48cee46ceab83faf5a32adb763c41b37d68cd7cc0a03c66",
    "cmdk-1.1.1.min.js": "902749e91d822e0a00b322a16e39ea667b52919f741f1e4ce681af3e554e6c1d",
    "react-hook-form-7.92.0.umd.js": "3ccfa784901f0f5ee70a1db8a1c167b75f4c03610eaa7433f97305639e5af824",
    "vaul-1.1.2.min.js": "15f01ba6d5ad6a92b11a3a3baea8262c001b2bdbd50421c013b86e91ba36b656",
    "input-otp-1.5.0.min.js": "a3cc8fd7367ff37684fcebbb605da72fe9784959f2921631ebddac6d5eeb5466",
    "react-resizable-panels-4.27.0.min.js": "fc6e8903fb5df1f3469abb2e65cffcdcd1f1bba0ad8e4a9d4f735216f17337bb",
    "katex-0.16.11/katex.min.css": "717bc9ae7853b61f0f76455dddf0ecd4f527a783f42de2ac24684899c1c46258",
    "katex-0.16.11/fonts/KaTeX_AMS-Regular.woff2": "0cdd387c9590a1a9f9794560022dbb59654a7d86f187aa0c81495ad42d3a7308",
    "katex-0.16.11/fonts/KaTeX_Caligraphic-Bold.woff2": "de7701e42cf1f4cf0b766c03fb27977207eee2f4fd5d76fa82188406da43ea4c",
    "katex-0.16.11/fonts/KaTeX_Caligraphic-Regular.woff2": "5d53e70ad607c2352162dec9e0923fb54ecdafaccbf604cd8dcf7d00facb989b",
    "katex-0.16.11/fonts/KaTeX_Fraktur-Bold.woff2": "74444efd593c005e3f4573b44524704c0af0a937fe911cca9e94068d0d140d3f",
    "katex-0.16.11/fonts/KaTeX_Fraktur-Regular.woff2": "51814d270d06ff0255dba0799994fa4d8c84d11f09951d47595f4abb1f3602dc",
    "katex-0.16.11/fonts/KaTeX_Main-Bold.woff2": "0f60d1b897938ec918c8ce073092411baf9438f6739465693ff18b0f9d20b021",
    "katex-0.16.11/fonts/KaTeX_Main-BoldItalic.woff2": "99cd42a3c072d918f2f44984a807cf7aa16e13545fd0875fc07c6c65f99e715b",
    "katex-0.16.11/fonts/KaTeX_Main-Italic.woff2": "97479ca6cce906abc961ecac96faa5f9ca2e61b8e7670d475826bcdee9a7c267",
    "katex-0.16.11/fonts/KaTeX_Main-Regular.woff2": "c2342cd8b869e01752a9321dc17213fc40d4d04c79688c1d43f2cf316abd7866",
    "katex-0.16.11/fonts/KaTeX_Math-BoldItalic.woff2": "dc47344dbb6cb5b655c8460d561f4df5f501b90c804ad3c6cec65fe322351ab1",
    "katex-0.16.11/fonts/KaTeX_Math-Italic.woff2": "7af58c5ec8f132a2ddde9027c6d7814decce4d3b822a11192a42a20e2e973264",
    "katex-0.16.11/fonts/KaTeX_SansSerif-Bold.woff2": "e99ae51144bf1232efcc1bfe5add36262c6866b0faab24fa75740e1b98577a62",
    "katex-0.16.11/fonts/KaTeX_SansSerif-Italic.woff2": "00b26ac825e2095056396e0553b8ac26d3f8ad158c3826e28b4c45b385c4714a",
    "katex-0.16.11/fonts/KaTeX_SansSerif-Regular.woff2": "68e8c73ef42afd3ccec58bf0fba302cce448938e7fc020a5e31f8a952eee1342",
    "katex-0.16.11/fonts/KaTeX_Script-Regular.woff2": "036d4e95149b69ff9bcc0cd55771efeb25ffa3947293e69acd78d5ac328c684b",
    "katex-0.16.11/fonts/KaTeX_Size1-Regular.woff2": "6b47c40166b6dbe21a5dfca7718413f2147fd2399be1ba605d8ad39cedf25dfe",
    "katex-0.16.11/fonts/KaTeX_Size2-Regular.woff2": "d04c54219f9eaec6d4d4fd42dfb28785975a4794d6b2fc71e566b9cd6db842dd",
    "katex-0.16.11/fonts/KaTeX_Size3-Regular.woff2": "73d591271b1604960cb10bb90fee021670af7297017e0e98480b332d11f51995",
    "katex-0.16.11/fonts/KaTeX_Size4-Regular.woff2": "a4af7d414440a1c1790825cfb700cf9cf43b0f2c4b04f0ebc523011ad9853ec0",
    "katex-0.16.11/fonts/KaTeX_Typewriter-Regular.woff2": "71d517d67827787cfabdf186914cc3358eda539e37931941f2b2fd4a21f68c0b",
}


@cache
def blob(filename: str) -> bytes:
    """A vendored file's bytes, read once and checked against its pinned sha256 (a changed file is refused)."""
    content = (VENDOR / filename).read_bytes()
    if hashlib.sha256(content).hexdigest() != SHA256[filename]:
        raise ValueError(f"the vendored {filename} does not match its pinned sha256 (vendor/VENDOR.md)")
    return content


def data(name: str) -> bytes:
    """A library's bytes (blob of its file)."""
    return blob(FILES[name])


def katex_files() -> dict[str, bytes]:
    """KaTeX's fonts as files of a version ({"_vendor/katex-0.16.11/fonts/...": bytes})."""
    return {PREFIX + filename: blob(filename) for filename in KATEX_FONTS}


@cache
def katex_style() -> str:
    """KaTeX's style sheet to inline in a page, its fonts named where katex_files() puts them."""
    return blob(KATEX_STYLE).decode("utf-8").replace("url(fonts/", f"url({PREFIX}{KATEX_DIR}/fonts/")


def style(name: str) -> str:
    return data(name).decode("utf-8")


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
