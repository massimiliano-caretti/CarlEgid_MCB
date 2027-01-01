"""
The pure evaluator of a change-approval policy: (policy, facts of the change) -> Decision. No I/O.

  merge    a rule of the policy matches and no hard limit stops it: CarlEgid may merge (runner.py reads the head again
           first)
  ask      the owner decides: the policy has errors or is not enabled, information is missing or not final (checks
           pending or absent, the review did not run, a force-push that cannot be told), or no rule matches
  refuse   a hard limit no policy can lift: the policy file itself (or anything under .carlegid/), a protected path,
           a file whose name may hold secrets, a binary / symbolic link / submodule / mode change, a diff over the
           policy's limits, a failing check, a review finding upheld by the adversarial verifiers (RG-7), a
           force-push, a base branch the policy does not name. The owner can still merge it by hand

The order is fixed: the policy's errors, then the refusals, then what is missing, then the rules in their order
(the first that matches wins). Each decision carries its reasons, in plain English, for the draft and the audit log.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.coding.approvals.policy import HARD_PROTECTED, POLICY_FILE, Parsed, Policy, Rule, first_match

MERGE, ASK, REFUSE = "merge", "ask", "refuse"
PASSING = {"pass", "skipped"}
FAILING = {"fail", "cancelled"}
SPECIAL_MODES = {"120000": "a symbolic link", "160000": "a submodule"}
MAX_REASONS = 8
DIFF_HEADER = re.compile(r"^diff --git (.+)$")


@dataclass
class ChangedFile:
    path: str
    old_path: str = ""            # a rename or a copy: the file's former name
    added: int = 0
    removed: int = 0
    binary: bool = False
    mode: str = ""                # a new or changed file mode (100755, 120000 symbolic link, 160000 submodule)
    mode_changed: bool = False
    deleted: bool = False
    sensitive: bool = False       # a name that may hold secrets (runner.py)

    def names(self) -> list[str]:
        return [name for name in (self.path, self.old_path) if name]


@dataclass
class Review:
    """The forge watcher's review of the same head commit (review_panel's result)."""
    ran: bool = False
    error: str = ""
    findings: list[dict] = field(default_factory=list)     # the findings left: severity, votes, message, file...


@dataclass
class Facts:
    base: str
    head_sha: str
    files: list[ChangedFile]
    checks: list[tuple[str, str]]                         # (name, pass | fail | pending | skipped | cancelled)
    review: Review
    force_pushed: bool | None = None                      # None = the forge could not tell
    draft: bool = False
    open: bool = True


@dataclass
class Decision:
    action: str
    rule: str = ""
    reasons: list[str] = field(default_factory=list)
    head_sha: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# The diff
# --------------------------------------------------------------------------- #

def _unquote(path: str) -> str:
    path = path.strip()
    if len(path) >= 2 and path[0] == path[-1] == '"':
        path = path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode("latin-1").decode(
            "utf-8", "replace")
    return path


def _side(path: str) -> str:
    path = _unquote(path)
    if path == "/dev/null":
        return ""
    return path[2:] if path[:2] in ("a/", "b/") else path


def _header_path(header: str) -> str:
    """The path of `diff --git a/P b/P` (same name on both sides; a rename is read from its own lines)."""
    if header.startswith('"'):
        end = header.find('"', 1)
        return _side(header[:end + 1]) if end > 0 else ""
    half = (len(header) - 1) // 2
    if header[half] == " " and header[2:half] == header[half + 3:]:
        return header[2:half]
    return _unquote(header.rsplit(" b/", 1)[-1]) if " b/" in header else ""


def parse_diff(diff: str) -> list[ChangedFile]:
    """The files of a unified git diff (gh pr diff / glab), their added / removed lines and special cases."""
    files: list[ChangedFile] = []
    current: ChangedFile | None = None
    in_hunk = False                                       # header lines only before the first @@ of a file
    for line in (diff or "").splitlines():
        header = DIFF_HEADER.match(line)
        if header:
            current, in_hunk = ChangedFile(_header_path(header.group(1))), False
            files.append(current)
            continue
        if current is None:
            continue
        if line.startswith("@@"):
            in_hunk = True
        elif in_hunk:
            if line.startswith("+"):
                current.added += 1
            elif line.startswith("-"):
                current.removed += 1
        elif line.startswith(("+++ ", "--- ")):
            side = _side(line[4:].split("\t")[0])
            if line.startswith("+++ ") and side:
                current.path = side
            elif line.startswith("--- ") and side and side != current.path:
                current.old_path = side
        elif line.startswith(("rename from ", "copy from ")):
            current.old_path = _unquote(line.split(" from ", 1)[1])
        elif line.startswith(("rename to ", "copy to ")):
            current.path = _unquote(line.split(" to ", 1)[1])
        elif line.startswith("deleted file mode "):
            current.deleted, current.mode = True, line.rsplit(" ", 1)[-1]
        elif line.startswith("new file mode "):
            current.mode = line.rsplit(" ", 1)[-1]
        elif line.startswith("new mode "):
            current.mode, current.mode_changed = line.rsplit(" ", 1)[-1], True
        elif line.startswith("index ") and line.count(" ") == 2:
            current.mode = current.mode or line.rsplit(" ", 1)[-1]
        elif line.startswith("Binary files ") or line == "GIT binary patch":
            current.binary = True
    return files


# --------------------------------------------------------------------------- #
# The evaluation
# --------------------------------------------------------------------------- #

def _upheld(finding: dict) -> bool:
    votes = finding.get("votes") or {}
    try:
        return int(votes.get("upheld") or 0) > int(votes.get("refuted") or 0)
    except (TypeError, ValueError):
        return True                                       # unreadable votes: treated as upheld


def _refusals(policy: Policy, facts: Facts) -> list[str]:
    reasons: list[str] = []
    protected = (*HARD_PROTECTED, *policy.protected)
    for changed in facts.files:
        for name in changed.names():
            if name == POLICY_FILE or name.startswith(".carlegid/"):
                reasons.append(f"{name}: a change to the approval policy is never approved by the policy")
            elif first_match(name, protected):
                reasons.append(f"{name}: protected path ({first_match(name, protected)})")
        if changed.sensitive:
            reasons.append(f"{changed.path}: its name may hold secrets")
        if changed.binary:
            reasons.append(f"{changed.path}: a binary file")
        if changed.mode in SPECIAL_MODES:
            reasons.append(f"{changed.path}: {SPECIAL_MODES[changed.mode]}")
        elif changed.mode_changed:
            reasons.append(f"{changed.path}: its file mode changes ({changed.mode})")
    lines = sum(changed.added + changed.removed for changed in facts.files)
    if lines > policy.max_lines:
        reasons.append(f"{lines} changed lines, over the policy's limit of {policy.max_lines}")
    if len(facts.files) > policy.max_files:
        reasons.append(f"{len(facts.files)} changed files, over the policy's limit of {policy.max_files}")
    failing = [name for name, state in facts.checks if state in FAILING]
    if failing:
        reasons.append(f"failing checks: {', '.join(failing[:5])}")
    upheld = [finding for finding in facts.review.findings if _upheld(finding)]
    if upheld:
        reasons.append(f"{len(upheld)} review finding(s) upheld by the verifiers: "
                       + "; ".join(str(f.get("message") or "")[:120] for f in upheld[:3]))
    if facts.force_pushed is True:
        reasons.append("the branch was force-pushed")
    if facts.base not in policy.branches:
        reasons.append(f"the base branch '{facts.base}' is not among the policy's branches ({', '.join(policy.branches)})")
    return reasons


def _missing(facts: Facts) -> list[str]:
    reasons: list[str] = []
    if not facts.open:
        reasons.append("the pull request is not open")
    if facts.draft:
        reasons.append("the pull request is a draft")
    if not facts.head_sha:
        reasons.append("the head commit is not known")
    if not facts.files:
        reasons.append("no changed file was read")
    if not any(state == "pass" for _, state in facts.checks):
        reasons.append("no check passed on the head commit")
    pending = [name for name, state in facts.checks if state not in PASSING | FAILING]
    if pending:
        reasons.append(f"checks not finished: {', '.join(pending[:5])}")
    if not facts.review.ran or facts.review.error:
        reasons.append("the review did not run" + (f": {facts.review.error[:200]}" if facts.review.error else ""))
    if facts.force_pushed is None:
        reasons.append("the forge could not tell whether the branch was force-pushed")
    return reasons


def rule_misses(rule: Rule, facts: Facts) -> list[str]:
    """Why `rule` does not match the change ([] = it matches)."""
    misses: list[str] = []
    for changed in facts.files:
        for name in changed.names():
            if not first_match(name, rule.paths):
                misses.append(f"{name} is outside its paths")
            elif rule.kinds and name.rsplit("/", 1)[-1].rpartition(".")[2].lower() not in rule.kinds:
                misses.append(f"{name} is not of its kinds ({', '.join(rule.kinds)})")
    lines = sum(changed.added + changed.removed for changed in facts.files)
    if rule.max_lines is not None and lines > rule.max_lines:
        misses.append(f"{lines} changed lines, over its {rule.max_lines}")
    if rule.max_files is not None and len(facts.files) > rule.max_files:
        misses.append(f"{len(facts.files)} changed files, over its {rule.max_files}")
    passed = {name for name, state in facts.checks if state == "pass"}
    missing_checks = [name for name in rule.checks if name not in passed]
    if missing_checks:
        misses.append(f"required checks not passed: {', '.join(missing_checks)}")
    left = facts.review.findings
    if rule.review == "clean" and left:
        misses.append(f"the review left {len(left)} finding(s)")
    elif rule.review == "low" and any(str(f.get("severity")) != "low" for f in left):
        misses.append("the review left findings above low severity")
    return misses


def evaluate(parsed: Parsed, facts: Facts) -> Decision:
    """The decision on one change (see the module docstring)."""
    head = facts.head_sha
    policy = parsed.policy
    if policy is None:
        return Decision(ASK, reasons=["the approval policy has errors: " + "; ".join(parsed.errors[:MAX_REASONS])],
                        head_sha=head)
    if not policy.enabled:
        return Decision(ASK, reasons=["the repository's approval policy is not enabled (enabled: true)"], head_sha=head)
    refusals = _refusals(policy, facts)
    if refusals:
        return Decision(REFUSE, reasons=refusals[:MAX_REASONS], head_sha=head)
    missing = _missing(facts)
    if missing:
        return Decision(ASK, reasons=missing[:MAX_REASONS], head_sha=head)
    reasons: list[str] = []
    for rule in policy.rules:
        misses = rule_misses(rule, facts)
        if not misses:
            names = ", ".join(changed.path for changed in facts.files[:5])
            return Decision(MERGE, rule.name, [f"rule '{rule.name}' matches: {names}"], head)
        reasons.append(f"rule '{rule.name}': " + "; ".join(misses[:3]))
    return Decision(ASK, reasons=["no rule matches", *reasons[:MAX_REASONS - 1]], head_sha=head)
