"""
The formulas of the form kind, checked before publishing: the same small grammar assets/form_eval.js evaluates in
the page (never eval or Function there, nothing evaluated here), so a formula the page could not read comes back
to the model as a problem to repair.

  repair(formula, labels)  the formula as the page reads it: '×' '÷' '−' '²' written as operators, Excel's ';' as ',',
                           a leading '=' dropped, a field or result named by its label ("Loan amount") replaced by its
                           name (loan_amount)
  check(formula)           (names the formula reads, problem or ""): the syntax checked, function names and their
                           number of arguments too
  FUNCTIONS                {name: (least, most) arguments}; ALIASES maps a few Italian names to them

Grammar (assets/form_eval.js is its twin; keep them in step):
  expr    := or
  or      := and (("or" | "||") and)*
  and     := not (("and" | "&&") not)*
  not     := ("not" | "!") not | compare
  compare := sum (("<" | "<=" | ">" | ">=" | "==" | "=" | "!=" | "<>") sum)?
  sum     := product (("+" | "-") product)*
  product := unary (("*" | "/") unary)*
  unary   := ("-" | "+") unary | power
  power   := postfix (("^" | "**") unary)?
  postfix := primary "%"?                       (5% is 0.05)
  primary := number | "text" | 'text' | true | false | name | name "(" args ")" | "(" expr ")"
Names are read without case: Rate and rate are the same.
"""

from __future__ import annotations

import re

MAX_FORMULA = 400
FUNCTIONS = {"min": (1, 99), "max": (1, 99), "sum": (1, 99), "avg": (1, 99), "round": (1, 2), "floor": (1, 1),
             "ceil": (1, 1), "pow": (2, 2), "sqrt": (1, 1), "abs": (1, 1), "if": (2, 3), "ln": (1, 1), "log": (1, 1),
             "exp": (1, 1), "mod": (2, 2), "today": (0, 0)}
ALIASES = {"se": "if", "arrotonda": "round", "radice": "sqrt", "potenza": "pow", "oggi": "today", "minimo": "min",
           "massimo": "max", "somma": "sum", "media": "avg", "average": "avg", "power": "pow", "int": "floor"}
WORDS = {"and", "or", "not", "true", "false"}
_TOKEN = re.compile(r"\s*(?:(?P<num>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)|(?P<name>[^\W\d]\w*)"
                    r"|(?P<str>\"[^\"]*\"|'[^']*')|(?P<op>\*\*|<=|>=|==|!=|<>|&&|\|\||[-+*/^%(),<>=!]))")
_SIGNS = str.maketrans({"×": "*", "·": "*", "÷": "/", "−": "-", "–": "-", "≤": "<=", "≥": ">=", "≠": "!=",
                        "“": '"', "”": '"', "‘": "'", "’": "'"})


def slug(text: str) -> str:
    """The name of a label: lower case, accents kept as letters, anything else '_' ('Loan amount (€)' -> loan_amount)."""
    return re.sub(r"[\W]+", "_", str(text).lower()).strip("_")[:40]


def repair(formula: str, labels: dict[str, str] | None = None) -> str:
    """The formula with the usual slips written as the grammar wants them (labels: {label: name})."""
    text = " ".join(str(formula).translate(_SIGNS).replace("²", "^2").replace("³", "^3").split())
    text = text[1:].strip() if text.startswith("=") and not text.startswith("==") else text
    if ";" in text and "," not in text:
        text = text.replace(";", ",")
    for label in sorted(labels or {}, key=len, reverse=True):       # the longest first: "total cost" before "total"
        if " " in label.strip() or not re.fullmatch(r"\w+", label.strip()):
            text = re.sub(rf"(?<![\w\"']){re.escape(label.strip())}(?![\w\"'])", labels[label], text, flags=re.I)
    return text


def _tokens(text: str) -> list[tuple[str, str]] | str:
    found, at = [], 0
    while at < len(text):
        if not text[at:].strip():
            break
        match = _TOKEN.match(text, at)
        if not match:
            return f"'{text[at:].strip()[:12]}' is not understood"
        kind = match.lastgroup or "op"
        found.append((kind, match.group(kind)))
        at = match.end()
    return found


class _Reader:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens, self.at, self.names = tokens, 0, []

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")

    def word(self) -> str:
        kind, text = self.peek()
        return text.lower() if kind in ("op", "name") else ""

    def take(self) -> tuple[str, str]:
        token = self.peek()
        self.at += 1
        return token

    def expect(self, op: str) -> None:
        if self.word() != op:
            raise ValueError(f"'{op}' expected" + (f" before '{self.peek()[1]}'" if self.peek()[0] != "end" else ""))
        self.take()

    def chain(self, words: tuple[str, ...], below) -> None:
        below()
        while self.word() in words:
            self.take()
            below()

    def expr(self) -> None:
        self.chain(("or", "||"), lambda: self.chain(("and", "&&"), self.negation))

    def negation(self) -> None:
        if self.word() in ("not", "!"):
            self.take()
            self.negation()
            return
        self.sum()
        if self.word() in ("<", "<=", ">", ">=", "==", "=", "!=", "<>"):
            self.take()
            self.sum()

    def sum(self) -> None:
        self.chain(("+", "-"), lambda: self.chain(("*", "/"), self.unary))

    def unary(self) -> None:
        if self.word() in ("-", "+"):
            self.take()
            self.unary()
            return
        self.primary()
        if self.word() == "%":
            self.take()
        if self.word() in ("^", "**"):
            self.take()
            self.unary()

    def primary(self) -> None:
        kind, text = self.take()
        if kind in ("num", "str") or (kind == "name" and text.lower() in ("true", "false")):
            return
        if kind == "name" and text.lower() not in WORDS:
            if self.word() == "(":
                self.call(ALIASES.get(text.lower(), text.lower()), text)
            else:
                self.names.append(text.lower())
            return
        if text == "(":
            self.expr()
            self.expect(")")
            return
        raise ValueError("the formula ends too soon" if kind == "end" else f"'{text}' is out of place")

    def call(self, name: str, written: str) -> None:
        self.take()
        if name not in FUNCTIONS:
            raise ValueError(f"unknown function '{written}' (use {', '.join(FUNCTIONS)})")
        count = 0
        if self.word() != ")":
            self.expr()
            count = 1
            while self.word() == ",":
                self.take()
                self.expr()
                count += 1
        self.expect(")")
        least, most = FUNCTIONS[name]
        if not least <= count <= most:
            raise ValueError(f"{name}() takes {least if least == most else f'{least} to {most}'} values, not {count}")


def check(formula: str) -> tuple[list[str], str]:
    """(the names the formula reads, in order and once each; the first problem, or "")."""
    if not str(formula).strip():
        return [], "the formula is empty"
    if len(formula) > MAX_FORMULA:
        return [], f"the formula is longer than {MAX_FORMULA} characters"
    tokens = _tokens(formula)
    if isinstance(tokens, str):
        return [], tokens
    reader = _Reader(tokens)
    try:
        reader.expr()
        if reader.peek()[0] != "end":
            raise ValueError(f"'{reader.peek()[1]}' is out of place")
    except ValueError as error:
        return list(dict.fromkeys(reader.names)), str(error)
    return list(dict.fromkeys(reader.names)), ""
