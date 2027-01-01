"""
The "theme" kind of an interface mod (RG-9): design tokens only. A theme is a list of CSS custom properties that
already exist in the interface (the names declared in the :root blocks of interface/css/*.css, the message box's own
--cmp-* excepted), each with a plain value: no selector but :root, no url(), no @import or other at-rule, no
expression(), only a few value functions (rgb, hsl, var, calc, color-mix...). The text colours must stay readable on
the surfaces: every text / background pair the theme touches is checked against WCAG AA (4.5:1), the defaults of
interface/css/tokens.css filling the side the theme leaves alone.

  allowed_tokens()          the token names a theme may set (read once from interface/css)
  parse(css) -> dict        {"--token": "value"} from ":root { ... }" or bare declarations; ValueError with the reason
  contrast_problems(tokens) the pairs under 4.5:1, as "--text on --bg-app is 3.2:1"
  render(tokens) -> str     the normalised theme.css (":root { ... }")
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

CSS_DIR = Path(__file__).resolve().parents[3] / "interface" / "css"
MAX_TOKENS = 80
MAX_VALUE = 200
FUNCTIONS = {"rgb", "rgba", "hsl", "hsla", "var", "calc", "min", "max", "clamp", "color-mix"}
COMPOSER_PREFIX = "--cmp-"                       # the message box's tokens: a mod never changes the chat bar
TEXTS = ("--text", "--text-soft", "--text-muted")
SURFACES = ("--bg-app", "--bg-sidebar", "--bg-elevated", "--bg-input", "--bg-user-bubble")
PAIRS = tuple((text, surface) for text in TEXTS for surface in SURFACES) + (("--on-accent", "--accent"),)
AA = 4.5

_ROOT_BLOCK = re.compile(r":root[^{]*\{([^{}]*)\}")
_DECLARATION = re.compile(r"^\s*(--[a-z0-9-]+)\s*:\s*(.+?)\s*$", re.S)
_VALUE = re.compile(r"^[#\w\s.,%()+\-/*\"']+$")


def _declarations(block: str) -> dict[str, str]:
    found = {}
    for part in block.split(";"):
        match = _DECLARATION.match(part)
        if match:
            found[match.group(1)] = match.group(2)
    return found


@functools.cache
def _defaults() -> dict[str, str]:
    """The first :root block of tokens.css: the dark theme, CarlEgid's default."""
    text = re.sub(r"/\*.*?\*/", "", (CSS_DIR / "tokens.css").read_text(encoding="utf-8"), flags=re.S)
    match = _ROOT_BLOCK.search(text)
    return _declarations(match.group(1)) if match else {}


@functools.cache
def allowed_tokens() -> frozenset[str]:
    names: set[str] = set()
    for path in sorted(CSS_DIR.glob("*.css")):
        text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        for block in _ROOT_BLOCK.findall(text):
            names.update(_declarations(block))
    return frozenset(name for name in names if not name.startswith(COMPOSER_PREFIX))


def _check_value(name: str, value: str) -> None:
    lowered = value.lower()
    if len(value) > MAX_VALUE or not _VALUE.match(value) or "\\" in value:
        raise ValueError(f"{name}: a plain value is needed (no url(), no braces, no semicolons)")
    for function in re.findall(r"([a-z-]+)\s*\(", lowered):
        if function not in FUNCTIONS:
            raise ValueError(f"{name}: {function}() is not allowed")
    if re.search(r"\(\s*\)", value) or value.count("(") != value.count(")"):
        raise ValueError(f"{name}: unbalanced or empty brackets")


def parse(css: str) -> dict[str, str]:
    """The tokens of a theme; ValueError (in English, the route wraps it) for anything that is not a token."""
    text = re.sub(r"/\*.*?\*/", "", css or "", flags=re.S).strip()
    if "@" in text or "<" in text:
        raise ValueError("at-rules (@import, @media...) and markup are not allowed")
    wrapped = re.fullmatch(r":root\s*\{([^{}]*)\}", text)
    if wrapped:
        text = wrapped.group(1)
    elif "{" in text or "}" in text:
        raise ValueError("only :root { ... } is allowed, no other selector")
    allowed = allowed_tokens()
    tokens: dict[str, str] = {}
    for part in (piece.strip() for piece in text.split(";")):
        if not part:
            continue
        match = _DECLARATION.match(part)
        if not match:
            raise ValueError(f"not a custom property: {part[:60]}")
        name, value = match.groups()
        if name not in allowed:
            raise ValueError(f"{name} is not one of the interface's design tokens")
        _check_value(name, value)
        tokens[name] = value
    if not tokens:
        raise ValueError("the theme sets no token")
    if len(tokens) > MAX_TOKENS:
        raise ValueError(f"at most {MAX_TOKENS} tokens")
    return tokens


def _rgb(value: str) -> tuple[float, float, float] | None:
    value = value.strip().lower()
    hexa = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", value)
    if hexa:
        digits = hexa.group(1)
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        return tuple(int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))
    rgb = re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)\s*(?:[,/]\s*(?:1|1\.0+|100%)\s*)?\)", value)
    if rgb:
        return tuple(min(int(rgb.group(i)), 255) / 255 for i in (1, 2, 3))
    return None


def _luminance(rgb: tuple[float, float, float]) -> float:
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first: str, second: str) -> float | None:
    """WCAG contrast of two opaque colours (#rgb, #rrggbb, rgb()); None when one is not such a colour."""
    a, b = _rgb(first), _rgb(second)
    if a is None or b is None:
        return None
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def contrast_problems(tokens: dict[str, str]) -> list[str]:
    """Each text / surface pair the theme touches that is under 4.5:1, or whose colour cannot be checked."""
    defaults = _defaults()
    problems = []
    for text, surface in PAIRS:
        if text not in tokens and surface not in tokens:
            continue
        fore, back = tokens.get(text, defaults.get(text, "")), tokens.get(surface, defaults.get(surface, ""))
        ratio = contrast_ratio(fore, back)
        if ratio is None:
            problems.append(f"{text} on {surface}: give both as #rrggbb or rgb() so the contrast can be checked")
        elif ratio < AA:
            problems.append(f"{text} on {surface} is {ratio:.1f}:1")
    return problems


def render(tokens: dict[str, str]) -> str:
    return ":root {\n" + "".join(f"  {name}: {value};\n" for name, value in tokens.items()) + "}\n"
