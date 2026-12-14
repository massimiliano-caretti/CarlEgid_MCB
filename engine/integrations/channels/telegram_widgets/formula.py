"""
The form kind's formulas read into the tree its page walks (engine/assistant/artifacts/kinds/assets/form_eval.js,
compile), here in Python, so the widget carries the trees and only a small walker (assets/form.js): its 9.7 KB
reader would not fit a widget's 4096 compressed bytes. Same grammar, same tokens (form_formula), same nodes:

  ["n", number]  ["s", text]  ["v", name]  ["f", function, [args]]  ["u", "-" | "+" | "!", node]
  ["b", operator, left, right]           5% is ["b", "/", 5, 100]; true / false are 1 / 0; names in lower case
Nothing is evaluated here and the widget never runs a formula as code (no eval, no Function).
"""

from __future__ import annotations

from engine.assistant.artifacts.kinds.form_formula import ALIASES, FUNCTIONS, MAX_FORMULA, WORDS, repair
from engine.assistant.artifacts.kinds.form_formula import _tokens as tokens      # the checker's own tokenizer

COMPARE = ("<", "<=", ">", ">=", "==", "=", "!=", "<>")


class _Reader:
    def __init__(self, found: list[tuple[str, str]]):
        self.tokens, self.at = found, 0

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")

    def word(self) -> str:
        kind, text = self.peek()
        return text.lower() if kind in ("op", "name") else ""

    def chain(self, ops: tuple[str, ...], below) -> list:
        left = below()
        while self.word() in ops:
            op = self.word()
            self.at += 1
            left = ["b", op, left, below()]
        return left

    def sum(self) -> list:
        return self.chain(("+", "-"), lambda: self.chain(("*", "/"), self.unary))

    def expr(self) -> list:
        return self.chain(("or", "||"), lambda: self.chain(("and", "&&"), self.negation))

    def negation(self) -> list:
        if self.word() in ("not", "!"):
            self.at += 1
            return ["u", "!", self.negation()]
        left = self.sum()
        op = self.word()
        if op in COMPARE:
            self.at += 1
            return ["b", op, left, self.sum()]
        return left

    def unary(self) -> list:
        op = self.word()
        if op in ("-", "+"):
            self.at += 1
            return ["u", op, self.unary()]
        node = self.primary()
        if self.word() == "%":
            self.at += 1
            node = ["b", "/", node, ["n", 100]]
        if self.word() in ("^", "**"):
            self.at += 1
            node = ["b", "^", node, self.unary()]
        return node

    def primary(self) -> list:
        kind, text = self.peek()
        self.at += 1
        low = text.lower()
        if kind == "num":
            return ["n", float(text) if any(c in text for c in ".eE") else int(text)]
        if kind == "str":
            return ["s", text[1:-1]]
        if kind == "name" and low in ("true", "false"):
            return ["n", 1 if low == "true" else 0]
        if kind == "name" and low not in WORDS:
            if self.word() != "(":
                return ["v", low]
            name = ALIASES.get(low, low)
            if name not in FUNCTIONS:
                raise ValueError(f"unknown function '{text}'")
            self.at += 1
            args = []
            if self.word() != ")":
                args.append(self.expr())
                while self.word() == ",":
                    self.at += 1
                    args.append(self.expr())
            self.expect(")")
            least, most = FUNCTIONS[name]
            if not least <= len(args) <= most:
                raise ValueError(f"{name}(): wrong count")
            return ["f", name, args]
        if text == "(":
            inner = self.expr()
            self.expect(")")
            return inner
        raise ValueError("the formula ends too soon" if kind == "end" else f"'{text}' is out of place")

    def expect(self, op: str) -> None:
        if self.word() != op:
            raise ValueError(f"'{op}' expected")
        self.at += 1


def tree(formula: str) -> list | None:
    """The formula's tree, None when the page could not read it either (its result shows "—")."""
    text = repair(formula)
    if not text or len(text) > MAX_FORMULA:
        return None
    found = tokens(text)
    if isinstance(found, str):
        return None
    reader = _Reader(found)
    try:
        node = reader.expr()
    except ValueError:
        return None
    return node if reader.at >= len(found) else None
