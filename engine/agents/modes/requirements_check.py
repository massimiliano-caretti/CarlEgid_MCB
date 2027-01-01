"""
Checking the requirements checklist of a coding turn at its end (the extraction and the data live in requirements.py,
which re-exports everything here under the same import path).

Every requirement is checked against the facts of the turn, deterministically when a check applies:
  scope        "don't touch anything else", "only change X"  -> files changed vs files named in the request
  protected    "don't modify config.py"                      -> those files are not in the changed files
  keep_api     "keep the API / signatures"                    -> no public def/function signature removed in the diff
  keep_type    "the amounts must stay Decimal"                -> uses of the type are not removed by the diff, no
                                                                float() conversion added for an exact type
  tests_pass   "the tests must pass", "don't break anything"  -> last test run after the last change, regressions
  add_tests    "add / write tests"                            -> a test file was added or changed
Before them, the request's own deterministic checks (engine/coding/verification/request_checks.py: rename, move,
delete, protected paths, a named failing test) that speak of a requirement: one failed = unmet with what was read or
run; all passed = their evidence goes to the other checks and to the judge (never "met" on their own).
Requirements without a deterministic check get ONE short model judgement (a single batched side question); a
conditional one ("only when <condition>") tells the judge to check both sides of the condition. With
agent.requirements_met_needs_evidence a model "MET" stands only on something run or checked; otherwise unchecked.
With an Intent Contract (agent.intent_contract) and no blocking scope requirement, files changed in the turn that are
unrelated to the goal are listed as an informational note (goal_scope_notes): never unmet, never sent back to fix.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.agents.modes.requirements import (
    ADD_TESTS, KEEP_API, KEEP_TYPE, MET, ONLY_WHEN, PENDING, PROTECTED, SCOPE, TESTS_PASS, UNCHECKED, UNMET, Ask,
    Requirement, RequirementSet, _names, files_in, folders_in, FILE_MENTION,
)
from engine.core.i18n import msg

logger = logging.getLogger(__name__)

JUDGEMENT_ANSWER_TOKENS = 350
JUDGEMENT_DIFF_CHARS = 3000
JUDGEMENT_REQUEST = (
    "[Requirements check] Check each requirement below against what you actually did in this turn. Answer with "
    "one line per requirement, exactly in this form:\n"
    "<number>: MET - <short evidence>\n<number>: NOT MET - <what is missing>\n<number>: UNSURE - <why>\n"
    "No other text, no tools.\n\nChanged files: {files}\nTests: {tests}\n{findings}Diff (excerpt):\n{diff}\n\n"
    "Requirements:\n{items}"
)

TEST_FILE = re.compile(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_[^/]+$|_test\.\w+$|\.(test|spec)\.\w+$", re.IGNORECASE)
REMOVED_SIGNATURE = re.compile(
    r"^-(?!--)\s*((?:export\s+)?(?:async\s+)?(?:def|function|func|fn|pub fn)\s+([A-Za-z_]\w*)\s*\(.*)$|"
    r"^-(?!--)\s*(class\s+([A-Za-z_]\w*)\b.*)$", re.MULTILINE)
TRIPLE_QUOTE = re.compile(r'"""|\'\'\'')
CLASS_LINE = re.compile(r"^class\s+([A-Za-z_]\w*)(.*)$")
JUDGEMENT_LINE = re.compile(r"^\s*\**\s*(\d+)\s*\**\s*[:.)-]\s*\**\s*(MET|NOT MET|UNMET|UNSURE)\b\**\s*[-:–—]?\s*(.*)$",
                            re.IGNORECASE | re.MULTILINE)
# A conditional requirement ("only when ...") is met only when BOTH sides of the condition behave as asked
CONDITIONAL_HINT = " (conditional: check that the behaviour applies only under the condition and is unchanged otherwise)"
# A model "MET" without anything run or checked after the last change (needs_evidence): the requirement stays unchecked
NOT_EVIDENCED = "judged met by the model, but nothing was run or checked after the last change"
# A conversion that loses the exactness of Decimal / Fraction values: float(x), round(x, 2) on a Decimal, math.fsum...
LOSSY_CONVERSION = re.compile(r"\bfloat\s*\(|\bround\s*\([^,)]*,\s*\d+\s*\)|\bmath\.fsum\s*\(|\bnp\.float\w*\s*\(")


@dataclass
class TurnFacts:
    """What the checks look at: files changed in the turn, the diff, the test evidence, verification findings."""
    changed_files: list[str] = field(default_factory=list)   # paths relative to the project (or names)
    diff: str = ""
    evidence: Any = None                                      # engine/agents/review/evidence_port.TurnEvidence
    findings: list[str] = field(default_factory=list)         # blocking verification / review findings (text)
    plan_files: list[str] = field(default_factory=list)
    contract: Any = None                                      # engine/agents/intent IntentContract (None: no goal scope)
    related_files: list[str] = field(default_factory=list)    # localization / related files of the turn, when known
    # The request's deterministic checks, run now (engine/coding/verification/request_checks.CheckResult)
    request_checks: list = field(default_factory=list)


def _matches(changed: str, mentioned: str) -> bool:
    changed, mentioned = changed.replace("\\", "/").removeprefix("./"), mentioned.replace("\\", "/").removeprefix("./")
    if mentioned.endswith("/"):                               # a folder: anything in it
        return changed.startswith(mentioned) or f"/{mentioned}" in changed
    return changed == mentioned or changed.endswith("/" + mentioned) or mentioned.endswith("/" + changed)


def _signature_key(line: str) -> str:
    """A definition line without what its callers never see: spacing, return annotation, the end of the line."""
    return re.sub(r"\s+", "", re.sub(r"\)\s*->[^:]*:", "):", line.strip()))


def _bases(text: str | None) -> set[str]:
    """The base classes of `class X(A, B):` or `class X extends A {` ("object" says nothing)."""
    words = re.sub(r"\b(?:extends|implements)\b", ",", re.split(r"[:{]", text or "", maxsplit=1)[0])
    return {name for name in re.split(r"[\s(),]+", words) if name and name != "object"}


def removed_signatures(diff: str) -> list[str]:
    """
    Public def / function / class lines the diff removes and does not add back in a form its callers accept: the same
    signature with another spacing or return annotation, the same class with more bases (`class Circle:` that became
    `class Circle(Shape):` was reported as a changed signature in 7 recorded turns, 14 false requirements).
    """
    lines = [line[1:].strip() for line in (diff or "").splitlines() if line.startswith("+") and not line.startswith("+++")]
    added = {_signature_key(line) for line in lines}
    classes: dict[str, list[set[str]]] = {}
    for line in lines:
        found = CLASS_LINE.match(line)
        if found:
            classes.setdefault(found.group(1), []).append(_bases(found.group(2)))
    names = []
    for match in REMOVED_SIGNATURE.finditer(diff or ""):
        line, name = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        if name.startswith("_") or _signature_key(line) in added:
            continue
        old = CLASS_LINE.match(line.strip())
        if old and any(_bases(old.group(2)) <= bases for bases in classes.get(name, [])):
            continue
        if name not in names:
            names.append(name)
    return names


def _stem(path: str) -> str:
    """Module name of a source or test file: tests/test_parser.py, parser_test.go, parser.spec.ts -> parser."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    name = re.sub(r"\.(test|spec)(?=\.\w+$)", "", name).rsplit(".", 1)[0]
    name = re.sub(r"^test_|_test$|_tests$", "", name)
    return name


def _folder(path: str) -> str:
    path = re.sub(r"^(?:\./)+", "", path.replace("\\", "/"))
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _contract_refs(contract: Any) -> list[str]:
    """File references of the contract: its context_refs (paths, or texts naming files) and files in its goal."""
    if contract is None:
        return []
    get = contract.get if isinstance(contract, dict) else (lambda key, default=None: getattr(contract, key, default))
    refs = []
    for ref in list(get("context_refs") or []) + [get("goal") or ""] + list(get("constraints") or []):
        text = str(ref or "")
        named = files_in(text)
        refs += named or ([text.strip()] if FILE_MENTION.fullmatch(text.strip()) else [])
    return refs


def unrelated_to_goal(changed: list[str], named: list[str], related: list[str] | None = None) -> list[str]:
    """
    Changed files unrelated to the goal. Related: named in the request or in the contract (named), localization /
    related files of the turn (related), test files of a related module, or a file in the same package directory
    (not the project root) as a named file. Nothing named or related: [] (no anchor to judge against).
    """
    anchors = [name for name in dict.fromkeys(list(named) + list(related or [])) if name]
    if not anchors or not changed:
        return []
    direct = [path for path in changed if any(_matches(path, name) for name in anchors)]
    # Package directories of the named files: as written in the request, or of the changed file they resolve to
    folders = {_folder(name) for name in named if name} | {_folder(path) for path in changed
                                                            if any(_matches(path, name) for name in named if name)}
    folders.discard("")
    stems = {_stem(path) for path in anchors + direct}
    unrelated = []
    for path in changed:
        if path in direct or _folder(path) in folders:
            continue
        if TEST_FILE.search(path.replace("\\", "/")) and _stem(path) in stems:
            continue
        unrelated.append(path)
    return unrelated


def goal_scope_notes(requirements: RequirementSet, facts: TurnFacts) -> list[str]:
    """
    Files changed outside the goal of the Intent Contract (informational). [] without a contract, or when a blocking
    scope requirement ("don't touch anything else") already checks the changed files against the request.
    """
    if facts.contract is None or not facts.changed_files:
        return []
    if any(item.kind == SCOPE and item.method == "diff" for item in requirements.items):
        return []
    named = list(requirements.request_files) + list(facts.plan_files) + _contract_refs(facts.contract)
    return unrelated_to_goal(facts.changed_files, named, facts.related_files)


def _relevant_checks(item: Requirement, facts: TurnFacts) -> list:
    return [result for result in facts.request_checks or () if result.check.mentioned_in(item.text)]


def from_request_checks(item: Requirement, facts: TurnFacts) -> bool:
    """
    The request's deterministic checks that speak of this requirement (a rename, a move, a delete, a protected path,
    a named failing test: engine/coding/verification/request_checks.py): one that failed makes it unmet, with what
    was read or run as the evidence (True). Passed ones never mark it met on their own (the requirement may ask more
    than they check): they are the evidence of checked_evidence() for the other checks and the judge.
    """
    failed = [result for result in _relevant_checks(item, facts) if result.ok is False]
    if not failed:
        return False
    item.status, item.evidence = UNMET, "; ".join(result.finding or result.evidence for result in failed)[:400]
    item.method = "check"
    return True


def checked_evidence(item: Requirement, facts: TurnFacts) -> str:
    """What the request's checks read or ran for this requirement, when every one of them passed ("" otherwise)."""
    relevant = _relevant_checks(item, facts)
    if not relevant or not all(result.ok for result in relevant):
        return ""
    return "; ".join(result.evidence for result in relevant)[:400]


def exercised(evidence: Any) -> bool:
    """The final code was run or tested after the last change, and nothing of it fails (claims.py's rule)."""
    if evidence is None or not getattr(evidence, "verified_after_last_change", False):
        return False
    run = getattr(evidence, "last_run", None)
    if run is not None and run.after_last_edit and not run.ok:
        return False
    return not getattr(evidence, "regressions", None)


def check_deterministic(item: Requirement, facts: TurnFacts, requirements: RequirementSet) -> bool:
    """Sets status/evidence when a deterministic check applies; False when the model has to judge."""
    if from_request_checks(item, facts):
        return True
    changed = facts.changed_files
    if item.kind == SCOPE:
        allowed = list(dict.fromkeys(requirements.request_files + facts.plan_files + folders_in(item.text)))
        if not allowed:
            return False                                       # nothing named: only the model can tell the scope
        extra = [path for path in changed if not any(_matches(path, name) for name in allowed)]
        if extra:
            item.status, item.evidence = UNMET, msg("Files changed outside the request: {files}", files=_names(extra))
        else:
            item.status, item.evidence = MET, (msg("Only the requested files were changed") if changed
                                               else msg("No file was changed"))
        item.method = "diff"
        return True
    if item.kind == PROTECTED:
        touched = [path for path in changed if any(_matches(path, name) for name in item.files)]
        if touched:
            item.status, item.evidence = UNMET, msg("Changed although it should not be: {files}", files=_names(touched))
        else:
            item.status, item.evidence = MET, msg("None of the protected files was changed")
        item.method = "diff"
        return True
    if item.kind == KEEP_API:
        if not changed:
            item.status, item.evidence, item.method = MET, msg("No file was changed"), "diff"
            return True
        names = removed_signatures(facts.diff)
        if names:
            item.status, item.evidence = UNMET, msg("Public signature changed: {names}", names=", ".join(names[:5]))
        else:
            item.status, item.evidence = MET, msg("No public signature changed")
        item.method = "diff"
        return True
    if item.kind == ADD_TESTS:
        tests = [path for path in changed if TEST_FILE.search(path.replace("\\", "/"))]
        if tests:
            item.status, item.evidence = MET, msg("Tests added or changed: {files}", files=_names(tests))
        else:
            item.status, item.evidence = UNMET, msg("No test file was added or changed")
        item.method = "diff"
        return True
    if item.kind == TESTS_PASS:
        return _check_tests(item, facts)
    if item.kind == KEEP_TYPE and item.detail:
        return _check_type_kept(item, facts.diff)
    return False


def type_uses(diff: str, type_name: str) -> tuple[int, int, bool]:
    """
    (uses of the type in removed lines, in added lines, a lossy conversion added) for a type the diff must keep. Only
    the code of the sources can convert a value: a test, a comment or a docstring that explains the old
    round(2.255, 2) was reported as a conversion added (3 recorded turns).
    """
    word = re.compile(rf"\b{re.escape(type_name)}\b")
    removed = added = 0
    exact = type_name.lower() in ("decimal", "fraction", "bigdecimal", "biginteger", "bigint")
    for line in (diff or "").splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += len(word.findall(line))
        elif line.startswith("-") and not line.startswith("---"):
            removed += len(word.findall(line))
    return removed, added, exact and any(LOSSY_CONVERSION.search(line) for line in added_code(diff))


def added_code(diff: str) -> list[str]:
    """The added lines of the source files, without comments and triple-quoted text (tests left out)."""
    kept: list[str] = []
    test_file = False
    for block in re.split(r"^(?=\+\+\+ |@@)", diff or "", flags=re.MULTILINE):
        head, _, body = block.partition("\n")
        if head.startswith("+++"):
            test_file = bool(TEST_FILE.search(head[3:].strip().removeprefix("b/")))
        elif head.startswith("@@") and not test_file:
            kept += _added_code_of_hunk([line for line in body.splitlines() if line.startswith(("+", " "))])
    return kept


def _added_code_of_hunk(lines: list[str]) -> list[str]:
    if sum(len(TRIPLE_QUOTE.findall(line)) for line in lines) % 2:   # it starts or ends inside a docstring: which one
        return [line[1:] for line in lines if line.startswith("+")]   # is unknown, so every line counts as code
    kept, quote = [], ""
    for line in lines:
        code, quote = _code_part(line[1:], quote)
        if line.startswith("+") and code.strip():
            kept.append(code)
    return kept


def _code_part(line: str, quote: str) -> tuple[str, str]:
    """(the code of a line, the triple quote left open): text inside triple quotes and # or // comments removed."""
    code = ""
    while line:
        if quote:
            _, closed, line = line.partition(quote)
            quote = "" if closed else quote
            continue
        found = TRIPLE_QUOTE.search(line)
        if not found:
            code += line
            break
        code += line[:found.start()] + '""'
        quote, line = found.group(0), line[found.end():]
    return re.sub(r"(?:^|\s)(?:#|//).*$", "", code), quote


def _check_type_kept(item: Requirement, diff: str) -> bool:
    """"keep X": the diff must not drop uses of X nor (for an exact type) add a float conversion; silent diff = judge."""
    removed, added, lossy = type_uses(diff, item.detail)
    if lossy:
        item.status, item.evidence = UNMET, msg("A float conversion was added although the values must stay {type}",
                                                type=item.detail)
    elif removed > added:
        item.status, item.evidence = UNMET, msg("{count} use(s) of {type} removed by the changes", count=removed - added,
                                                type=item.detail)
    elif added or removed:
        item.status, item.evidence = MET, msg("{type} is still used in the changed lines", type=item.detail)
    else:
        return False                                           # the diff never mentions the type: the model judges
    item.method = "diff"
    return True


def _check_tests(item: Requirement, facts: TurnFacts) -> bool:
    evidence = facts.evidence
    if evidence is None:
        return False
    item.method = "tests"
    run = evidence.last_run
    if evidence.regressions:
        item.status, item.evidence = UNMET, msg("{count} tests still fail: {tests}", count=len(evidence.regressions),
                                                tests=", ".join(evidence.regressions[:4]))
    elif run is None:
        if evidence.tests_available is False:
            item.status, item.evidence, item.method = UNCHECKED, "", ""
            return False                                       # no tests in the project: the model judges
        item.status, item.evidence = UNMET, msg("Not verified: no tests were run in this turn.")
    elif not run.ok:
        failing = run.failing or []
        item.status, item.evidence = UNMET, msg("{count} tests still fail: {tests}", count=run.failures or 1,
                                                tests=", ".join(failing[:4]) or "see the test output")
    elif not run.after_last_edit:
        item.status, item.evidence = UNMET, msg("Not verified: tests were not run after the last change.")
    else:
        item.status, item.evidence = MET, msg("Tests pass after the last change")
    return True


def parse_judgement(answer: str) -> dict[int, tuple[str, str]]:
    verdicts = {}
    for number, verdict, reason in JUDGEMENT_LINE.findall(answer or ""):
        word = verdict.upper()
        status = MET if word == "MET" else (UNMET if word in ("NOT MET", "UNMET") else UNCHECKED)
        verdicts[int(number)] = (status, reason.strip().strip("*").strip()[:240])
    return verdicts


def _tests_line(evidence: Any) -> str:
    run = getattr(evidence, "last_run", None) if evidence is not None else None
    if run is None:
        return "not run"
    state = "passed" if run.ok else f"{run.failures} failing"
    return f"last run {state}{'' if run.after_last_edit else ' (before the last change)'}"


async def check_requirements(requirements: RequirementSet | None, facts: TurnFacts, ask: Ask | None = None,
                             needs_evidence: bool = False) -> list[Requirement]:
    """
    Checks every requirement (deterministic first, one batched model judgement for the rest).
    Returns the unmet ones. Statuses are recomputed at every call (after a fix round they may change).
    needs_evidence (agent.requirements_met_needs_evidence): the model's "MET" stands only on something run or checked
    (the final code exercised after the last change with nothing failing, or the request's checks of that
    requirement passed); otherwise the requirement stays unchecked (bench 2026-12-12, task 10: "met" with invented
    evidence after a failing script).
    """
    if not requirements:
        return []
    undecided = []
    for item in requirements.items:
        item.status, item.evidence, item.method = PENDING, "", ""
        if not check_deterministic(item, facts, requirements):
            undecided.append(item)
    if undecided and ask is not None:
        findings = "".join(f"- {text}\n" for text in facts.findings[:6])
        checked = {item.id: checked_evidence(item, facts) for item in undecided}
        prompt = JUDGEMENT_REQUEST.format(
            files=", ".join(facts.changed_files[:12]) or "none", tests=_tests_line(facts.evidence),
            findings=f"Open findings of the automatic checks:\n{findings}" if findings else "",
            diff=(facts.diff or "(no changes)")[:JUDGEMENT_DIFF_CHARS],
            items="\n".join(f"{item.id}. {item.text}{CONDITIONAL_HINT if item.kind == ONLY_WHEN else ''}"
                            + (f" (checked: {checked[item.id]})" if checked[item.id] else "") for item in undecided))
        try:
            verdicts = parse_judgement(await ask(prompt, JUDGEMENT_ANSWER_TOKENS))
        except Exception as exc:
            logger.warning("Requirements judgement failed: %s", exc)
            verdicts = {}
        ran = exercised(facts.evidence)
        for item in undecided:
            status, reason = verdicts.get(item.id, (UNCHECKED, ""))
            item.status, item.evidence, item.method = status, reason, "model" if item.id in verdicts else ""
            if status == MET and needs_evidence and not ran:
                if checked[item.id]:
                    item.evidence = f"{reason} (checked: {checked[item.id]})" if reason else checked[item.id]
                else:
                    item.status, item.evidence = UNCHECKED, NOT_EVIDENCED
    for item in requirements.items:
        if item.status == PENDING:
            item.status = UNCHECKED
    try:
        requirements.scope_notes = goal_scope_notes(requirements, facts)     # informational: never unmet
    except Exception as exc:
        logger.warning("Goal scope note not computed: %s", exc)
        requirements.scope_notes = []
    requirements.checked = True
    return requirements.unmet()


def changed_files_of(context, modified: list[Path] | None = None) -> list[str]:
    """Files really changed in the turn (content differs from the restore point), relative to the project."""
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    store = getattr(getattr(context, "services", None), "checkpoints", None)
    paths: list[Path] = []
    recorded = False                              # the restore point lists the turn's files (even if all reverted)
    try:
        changes = store.turn_changes(context.conversation_id) if store else []
        recorded = bool(changes)
        for path, original in changes:
            current = path.read_text(encoding="utf-8", errors="replace") if path.exists() else None
            if current != original:
                paths.append(path)
    except Exception as exc:
        logger.warning("Changed files of the turn not read: %s", exc)
        paths, recorded = [], False
    if not recorded:                              # no store, an error, or nothing recorded: the loop's list
        paths = [Path(p) for p in modified or []]
    names = []
    for path in paths:
        try:
            name = str(path.relative_to(root)) if root else str(path)
        except ValueError:
            name = str(path)
        if name not in names:
            names.append(name)
    return names
