"""
Remove the internal planning codes (I12, D18, T27, R8.1, PD25, GR3, PT16, D-R13-8, AR-3, TM-5, CN-1, TODO_PERSONALITY
...) from the comments and docstrings of the export. Code is never touched: only comment tokens, Python docstrings (bare
string statements), whole-line or trailing comments of the other languages and the prose of Markdown files (never their
fenced code, inline code, URLs or quoted text; strip_markdown) are rewritten, and every rewritten file is checked
before it is written (Python: same AST once docstrings are blanked; JS: node --check; YAML: same parsed data; shell:
bash -n; Markdown: same front matter data, fenced blocks and kept spans). A file that fails its check is left as it
was and listed.

    python scripts/dev/strip_planning_codes.py [--dry-run] [ROOT]   # default ROOT: the current directory
                                                                    # --dry-run: list the changed lines, write nothing
"""
import ast
import io
import re
import subprocess
import sys
import tempfile
import tokenize
from pathlib import Path

import yaml

_ILLUMINANTS = r"(?!(?:50|55|65|75|93)\b)"   # D50 / D65 ... are CIE illuminants, not decisions
# The dashed families of the architecture / tool-model / connector plans (AR-3, TM-5, CN-1): never anything else.
_DASHED = r"(?:AR|TM|CN)-"
_FAMILY = r"(?:" + _DASHED + r"|PD|GR|PT|R|D(?!0)" + _ILLUMINANTS + r"|I|T|P|Q|X)"
# Science / engineering code (domains, sandbox helpers) is full of T1, P2, D3, I0, R12 that are formulas or formats:
# there only the families that cannot be anything else are stripped (I12-I999, D10-D99, R8.1, PD, GR, PT).
_SCIENCE_FAMILY = r"(?:" + _DASHED + r"|PD|GR|PT|R(?=\d{1,3}\.\d)|D" + _ILLUMINANTS + r"(?=[1-9]\d\b)|I(?=[1-9]\d))"


# The sub-items of the improvement plans (I219-5, I218 P1-4, I217 M1, I218 P1-8 a) and the items of
# the owner's TODO and launch plan (TODO item 83, TODO.md 3a, TODO.md LAUNCH PLAN rule L0.4): never a formula.
_SUB_ITEM = (r"(?:I\d{2,3}(?:-\d{1,2}|\s+P\d-\d{1,2}(?:\s[a-z]\b)?|\s+M\d(?:\s[a-z]\b)?)\b"
             r"|TODO(?:\.md)?\s+(?:item\s+)?\d{1,3}[a-z]?\b"
             r"|(?:TODO\.md\s+)?LAUNCH\s+PLAN(?:\s+rules?)?(?:\s+L\d(?:\.\d)?)?\b)")


def _ref(family: str) -> str:
    """One planning reference of the given letter family (with its optional prefix and item numbers)."""
    return (r"(?:(?:the owner's |TODO_PERSONALITY\s+|TODO |decision |Decision |Test )?"
            r"(?:D-R\d{1,3}(?:\.\d{1,3})?-\d{1,3}[a-z]?|" + _SUB_ITEM + "|" + family + r"\d{1,3}(?:\.\d{1,3})?[a-z]?\b"
            r"(?:-" + family + r"\d{1,3}(?:\.\d{1,3})?\b)?"
            r"(?: items? \d+(?:(?:, ?| ?- ?| and )\d+)*)?(?: pending)?)"
            r"|TODO_PERSONALITY(?: s\.\d+)?)")


def _list(family: str) -> str:
    """A run of references: "R8.1, R8.15 / PD25"."""
    return _ref(family) + r"(?:\s*(?:,|/|\+|;| and)\s*" + _ref(family) + r")*"


# Codes that never mean anything else (single letters such as T1 or P2 can be physics): removed even outside lists.
_UNAMBIGUOUS = (r"(?:(?:the owner's |TODO_PERSONALITY\s+|TODO(?:\.md)? )?"
                r"(?:D-R\d{1,3}(?:\.\d{1,3})?-\d{1,3}[a-z]?|" + _SUB_ITEM + r"|(?:" + _DASHED + r"|PD|GR|PT)\d{1,3}[a-z]?\b"
                r"|R\d{1,2}\.\d{1,2}\b(?: items? \d+)?)|TODO_PERSONALITY(?: s\.\d+)?)")


def _rules(family: str) -> list:
    """The rewrite rules for one letter family."""
    refs = _list(family)
    return [
        (re.compile(r"\(D9 is shell\)"), "(shell lines only)"),
        (re.compile(r" \(" + refs + r"\)"), ""),                              # "text (R8.1)"   -> "text"
        (re.compile(r"\(" + refs + r"(?::|,|;| -)\s+"), "("),                 # "(R8.1: text)"  -> "(text)"
        (re.compile(r"(?:,|;| /| -) ?" + refs + r"\)"), ")"),                  # "(text, R8.1)"  -> "(text)"
        (re.compile(r"(?<![\w.(/-])" + refs + r"(?::|,| -) (?=\S)"), ""),     # "R8.1: text"    -> "text"
        (re.compile(r"(?:,|;| /) ?" + _UNAMBIGUOUS + r"(?=[\s,;:)]|\.(?!\w)|$)"), ""),  # "text, PD25" -> "text"
        (re.compile(r"(?<![\w.(/-])(?:the |a )?" + _UNAMBIGUOUS + r" ?"), ""),  # "the PD25 rule" -> "rule"
    ]


# Outside the science code also the bare item numbers of the plans ("R7 4, 7", "-R9.5", "R11.12's", "D86 (a)", "X1").
_PLAN_ITEM = (r"(?:(?:the owner's |TODO_PERSONALITY\s+)?-?(?:R|GR|PD)\d{1,2}(?:\.\d{1,2})?"
              r"(?:-(?:R|GR|PD)\d{1,2}(?:\.\d{1,2})?)?(?:'s)?(?: gap)?"
              r"(?: items? \d+(?:(?:, ?| and )\d+)*| \d{1,2}(?:, \d{1,2})*(?=[,;)\s]))?"
              r"|D\d{2}\b(?: \(a\))?|X\d\b|PT\d{1,2}\b|TODO_PERSONALITY(?:\.md)?(?: section \d+| s\.\d+)?"
              r"|P\d-\d{1,2}(?:\s\d{1,2}[a-z])?\b)")              # P2-10, P1-9 22d (a formula in science code)
_PLAN_RULES = [
    (re.compile(r" \(" + _PLAN_ITEM + r"\)"), ""),                          # "text (P2-10)" -> "text"
    # a period ends a code only when no word follows it: "docs/plans/R28.5-notes.md" is a path, never
    # "docs/plans.5-notes.md"
    (re.compile(r"(?:,|;| /|/) ?" + _PLAN_ITEM + r"(?=[\s,;:)]|\.(?!\w)|$)"), ""),
    (re.compile(r"(?<![\w./-])(?:the |a )?" + _PLAN_ITEM + r"(?::|,)? ?(?=[\w(\s\"']|$)"), ""),
]
# Run only on a comment the rules above changed: the punctuation a removed reference leaves behind.
_TIDY = [
    (re.compile(r"\((?:\s*[;,])+\s*"), "("),
    (re.compile(r"(?:\s*[;,]| /)+\s*\)"), ")"),
    (re.compile(r" \(\s*\)"), ""),
    (re.compile(r"(?<=\w):[ \t]+\.(?=\s|$)"), "."),           # "campaign: TODO.md AR-33." -> "campaign."
    (re.compile(r"(?<=\S) ?([;,]) ?[;,]"), r"\1"),
]
RULES = _rules(_FAMILY) + _PLAN_RULES
SCIENCE_RULES = _rules(_SCIENCE_FAMILY)
SCIENCE_DIRS = ("engine/domains/", "engine/sandbox/helpers/", "engine/formats/", "engine/tools/formats/")
EXTENSIONS = (".py", ".js", ".mjs", ".ts", ".kt", ".sh", ".yaml", ".yml", ".md")
DIRS = ("engine", "interface", "integrations", "config", "scripts")


def strip_codes(text: str, rules: list = RULES) -> str:
    """The text without the planning codes."""
    original = text
    for pattern, replacement in rules:
        text = pattern.sub(replacement, text)
    if text != original:
        for pattern, replacement in _TIDY:
            text = pattern.sub(replacement, text)
    return text


def _blank_docstrings(source: str) -> str:
    """ast.dump of the source with every bare string statement blanked (the code, without its prose)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            node.value.value = ""
    return ast.dump(tree, include_attributes=False)


def strip_python(text: str, rules: list = RULES) -> str:
    """Rewrite only the comment tokens and the docstring tokens of a Python source."""
    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    spans = []
    boundary = (tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING)
    for i, tok in enumerate(tokens):
        if tok.type == tokenize.COMMENT:
            spans.append(tok)
        elif tok.type == tokenize.STRING:
            prev = next((t for t in reversed(tokens[:i]) if t.type not in (tokenize.NL, tokenize.COMMENT)), None)
            nxt = next((t for t in tokens[i + 1:] if t.type != tokenize.COMMENT), None)
            if (prev is None or prev.type in boundary) and nxt is not None and nxt.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                spans.append(tok)
    out = text
    for tok in reversed(spans):
        a = starts[tok.start[0] - 1] + tok.start[1]
        b = starts[tok.end[0] - 1] + tok.end[1]
        out = out[:a] + strip_codes(out[a:b], rules) + out[b:]
    return out


_LINE_COMMENT = {".js": "//", ".mjs": "//", ".ts": "//", ".kt": "//", ".sh": "#", ".yaml": "#", ".yml": "#"}


def strip_lines(text: str, suffix: str, rules: list = RULES) -> str:
    """Rewrite whole-line comments and trailing comments whose code part holds no string or slash."""
    marker = _LINE_COMMENT[suffix]
    out = []
    for line in text.splitlines(keepends=True):
        body = line.lstrip()
        if body.startswith(marker) or (marker == "//" and body.startswith(("/*", "*"))):
            if not body.startswith("#!"):
                line = line[:len(line) - len(body)] + strip_codes(body, rules)
        else:
            idx = line.find(" " + marker + " ")
            code = line[:idx]
            if (idx > 0 and not re.search(r"[`\\]", code) and code.count('"') % 2 == 0 and code.count("'") % 2 == 0
                    and (marker != "#" or "#" not in code)):
                line = line[:idx] + strip_codes(line[idx:], rules)
        out.append(line)
    return "".join(out)


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# Never rewritten in Markdown prose: inline code, autolinks / link targets / bare URLs, and double-quoted text (the
# examples of the instruction files, e.g. {"D10": "=SUM(D2:D9)"}, are cell names, not decisions).
_MD_KEEP = re.compile(r"(`+)[^`]*?\1|<[a-z][\w+.-]*:[^>\s]*>|\]\([^)\s]*(?:\s+\"[^\"]*\")?\)|[a-z][\w+.-]*://[^\s)>\]]+"
                      r"|\"[^\"\n]*\"", re.I)


def _md_line(line: str, rules: list) -> str:
    """One prose line of Markdown without its codes; the _MD_KEEP spans stay byte for byte."""
    kept: list[str] = []

    def hide(match: re.Match) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    new = strip_codes(_MD_KEEP.sub(hide, line), rules)
    return re.sub(r"\x00(\d+)\x00", lambda match: kept[int(match.group(1))], new)


def _md_parts(text: str) -> tuple[str, list[tuple[bool, str]]]:
    """(the YAML front matter with its delimiters, [(is code, line)]): fenced blocks are code, the rest prose."""
    lines = text.splitlines(keepends=True)
    front = ""
    if lines and lines[0].rstrip("\r\n") == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") in ("---", "...")), None)
        if end is not None:
            front, lines = "".join(lines[:end + 1]), lines[end + 1:]
    parts, fence = [], ""
    for line in lines:
        opened = _FENCE.match(line)
        if fence:
            parts.append((True, line))
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence) \
                    and not line.strip().strip(fence[0]):
                fence = ""
        elif opened:
            fence = opened.group(1)
            parts.append((True, line))
        else:
            parts.append((False, line))
    return front, parts


def strip_markdown(text: str, rules: list = RULES) -> str:
    """
    Rewrite the prose of a Markdown file (headings, lists, paragraphs, HTML comments) and the comment lines of its
    YAML front matter; fenced code blocks, inline code, URLs and quoted text are never touched.
    """
    front, parts = _md_parts(text)
    if front:
        front = strip_lines(front, ".yaml", rules)
    return front + "".join(line if code else _md_line(line, rules) for code, line in parts)


def _md_invariants(text: str) -> tuple:
    """What a Markdown rewrite must leave as it was: the front matter's data, the fenced blocks, the kept spans."""
    front, parts = _md_parts(text)
    data = yaml.safe_load("".join(front.splitlines(keepends=True)[1:-1])) if front else None
    return (data, [line for code, line in parts if code],
            [span.group(0) for code, line in parts if not code for span in _MD_KEEP.finditer(line)])


def check(original: str, new: str, suffix: str) -> bool:
    """True when the rewrite left the code as it was."""
    try:
        if suffix == ".md":
            return _md_invariants(original) == _md_invariants(new)
        if suffix == ".py":
            return _blank_docstrings(original) == _blank_docstrings(new)
        if suffix in (".yaml", ".yml"):
            return yaml.safe_load(original) == yaml.safe_load(new)
        if suffix in (".js", ".mjs", ".sh"):
            with tempfile.NamedTemporaryFile("w", suffix=".mjs" if suffix == ".mjs" else suffix, delete=False) as tmp:
                tmp.write(new)
            cmd = ["bash", "-n", tmp.name] if suffix == ".sh" else ["node", "--check", tmp.name]
            ok = subprocess.run(cmd, capture_output=True).returncode == 0
            Path(tmp.name).unlink()
            return ok
        return True   # .kt/.ts: only comment lines were touched
    except Exception:
        return False


def rewrite(text: str, suffix: str, rules: list) -> str:
    """The file's text without the planning codes (by its kind)."""
    if suffix == ".py":
        return strip_python(text, rules)
    if suffix == ".md":
        return strip_markdown(text, rules)
    return strip_lines(text, suffix, rules)


def changed_lines(text: str, new: str) -> list[str]:
    """The lines a rewrite changes, as "-old" / "+new" pairs (the dry run's listing)."""
    import difflib
    return [line.rstrip("\n") for line in difflib.unified_diff(text.splitlines(), new.splitlines(), lineterm="", n=0)
            if line[:1] in "-+" and not line.startswith(("---", "+++"))]


def main() -> None:
    args = [arg for arg in sys.argv[1:] if arg != "--dry-run"]
    dry_run = "--dry-run" in sys.argv[1:]
    if not args:                                  # never "." by default: run from the dev root it rewrote the dev repo
        sys.exit("usage: strip_planning_codes.py ROOT [--dry-run]  (ROOT: the exported copy)")
    root = Path(args[0]).resolve()
    if root == Path(__file__).resolve().parents[2] and not dry_run:
        sys.exit("refused: ROOT is this development repository itself (use --dry-run to only list)")
    changed, refused = [], []
    for directory in DIRS:
        for path in sorted((root / directory).rglob("*")):
            rel = path.relative_to(root).as_posix()
            if (not path.is_file() or not rel.endswith(EXTENSIONS) or "/test" in rel or "/vendor/" in rel
                    or ".min." in rel or "node_modules" in rel or rel.endswith("llamacpp_backend.py")):
                continue
            text = path.read_text(encoding="utf-8")
            rules = SCIENCE_RULES if rel.startswith(SCIENCE_DIRS) else RULES
            try:
                new = rewrite(text, path.suffix, rules)
            except (tokenize.TokenError, SyntaxError):
                refused.append(rel)
                continue
            if new == text:
                continue
            if not check(text, new, path.suffix):
                refused.append(rel)
                continue
            if dry_run:
                print(rel)
                for line in changed_lines(text, new):
                    print("   ", line)
            else:
                path.write_text(new, encoding="utf-8")
            changed.append(rel)
    print(len(changed), "files would change (dry run: nothing written)" if dry_run else "files changed")
    for name in [] if dry_run else changed:
        print("  ", name)
    print(len(refused), "files left unchanged (the rewrite would have touched code)")
    for name in refused:
        print("  ", name)


if __name__ == "__main__":
    main()
