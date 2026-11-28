"""
A small TeX subset as MathML, so a document's math needs no script and no network.

  to_mathml(tex, display)   <math> for: letters, numbers, operators, ^ and _ (also together), \\frac, \\sqrt,
                            \\text, \\left / \\right, Greek letters and the common symbols; anything else (an unknown
                            command, unbalanced braces) falls back to the TeX source in a plain span
Every character that reaches the output is escaped.
"""

from __future__ import annotations

import re
from html import escape

SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
    "eta": "η", "theta": "θ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ",
    "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "infty": "∞", "partial": "∂", "nabla": "∇", "hbar": "ℏ", "ell": "ℓ",
}
OPERATORS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "neq": "≠", "ne": "≠", "approx": "≈", "equiv": "≡", "sim": "∼", "propto": "∝", "to": "→", "rightarrow": "→",
    "leftarrow": "←", "Rightarrow": "⇒", "Leftrightarrow": "⇔", "in": "∈", "notin": "∉", "subset": "⊂",
    "subseteq": "⊆", "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃", "sum": "∑", "prod": "∏", "int": "∫",
    "oint": "∮", "ldots": "…", "cdots": "⋯", "lim": "lim", "log": "log", "ln": "ln", "sin": "sin", "cos": "cos",
    "tan": "tan", "exp": "exp", "max": "max", "min": "min", ",": " ", ";": " ", "quad": " ", "qquad": "  ",
}
_TOKEN = re.compile(r"\\([A-Za-z]+|.)|(\d+(?:\.\d+)?)|([A-Za-z])|(\s+)|(.)", re.S)
MAX_TEX_CHARS = 4000


class _Unsupported(Exception):
    pass


class _Parser:
    def __init__(self, tex: str) -> None:
        self.tokens = [match for match in _TOKEN.finditer(tex) if not match.group(4)]
        self.at = 0

    def peek(self):
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self):
        token = self.peek()
        if token is None:
            raise _Unsupported("end")
        self.at += 1
        return token

    def row(self) -> str:
        items = []
        while (token := self.peek()) is not None:
            if token.group(0) == "}":
                break
            items.append(self.scripted())
        return "".join(items)

    def group(self) -> str:
        token = self.take()
        if token.group(0) == "{":
            inner = self.row()
            if self.take().group(0) != "}":
                raise _Unsupported("brace")
            return f"<mrow>{inner}</mrow>"
        self.at -= 1
        return self.atom()

    def scripted(self) -> str:
        base = self.atom()
        sub = sup = None
        while (token := self.peek()) is not None and token.group(0) in ("^", "_"):
            self.at += 1
            if token.group(0) == "^":
                sup = self.group()
            else:
                sub = self.group()
        if sub and sup:
            return f"<msubsup>{base}{sub}{sup}</msubsup>"
        if sup:
            return f"<msup>{base}{sup}</msup>"
        return f"<msub>{base}{sub}</msub>" if sub else base

    def atom(self) -> str:
        token = self.take()
        command, number, letter, _, other = token.groups()
        if number:
            return f"<mn>{number}</mn>"
        if letter:
            return f"<mi>{letter}</mi>"
        if command is not None:
            return self.command(command)
        if other == "{":
            self.at -= 1
            return self.group()
        if other in ("}", "^", "_"):
            raise _Unsupported(other)
        return f"<mo>{escape(other)}</mo>"

    def command(self, name: str) -> str:
        if name == "frac":
            return f"<mfrac>{self.group()}{self.group()}</mfrac>"
        if name == "sqrt":
            return f"<msqrt>{self.group()}</msqrt>"
        if name in ("text", "mathrm", "operatorname"):
            if self.take().group(0) != "{":
                raise _Unsupported("text")
            words = []
            while (token := self.take()).group(0) != "}":
                words.append(token.group(0))
            return f"<mtext>{escape(''.join(words))}</mtext>"
        if name in ("left", "right"):
            fence = self.take().group(0).lstrip("\\")
            return "" if fence == "." else f'<mo stretchy="true">{escape(fence)}</mo>'
        if name in SYMBOLS:
            return f"<mi>{SYMBOLS[name]}</mi>"
        if name in OPERATORS:
            return f"<mo>{escape(OPERATORS[name])}</mo>"
        if name in ("{", "}", "\\", "%", "$", "&", "#", "_"):
            return f"<mo>{escape(name)}</mo>"
        raise _Unsupported(name)


def to_mathml(tex: str, display: bool = False) -> str:
    """MathML for `tex`, or the escaped source in a span when the subset does not cover it; data-tex keeps the source
    (the document editor writes it back as $...$ / $$...$$)."""
    css = "math math-block" if display else "math"
    try:
        if len(tex) > MAX_TEX_CHARS:
            raise _Unsupported("long")
        parser = _Parser(tex)
        body = parser.row()
        if parser.peek() is not None:
            raise _Unsupported("trailing")
    except _Unsupported:
        tag = "div" if display else "span"
        return f'<{tag} class="{css} math-plain" data-tex="{escape(tex)}"><code>{escape(tex)}</code></{tag}>'
    mode = ' display="block"' if display else ""
    return f'<math class="{css}"{mode} data-tex="{escape(tex)}"><mrow>{body}</mrow></math>'
