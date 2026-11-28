"""
The three outcomes of a verification: passed, failed, could not verify.

A check that gives no usable verdict - the checker crashed, timed out or is missing, its answer is unreadable or does
not follow the verdict schema - is never a pass: callers keep it apart, show it as "not verified" and never count it
as clean (audit 2026-10-14 #4).

    verdict = parse_model_verdict(text)       # the {"ok", "problems"} JSON a model reviewer was asked for, validated
    verdict.status                            # passed | failed | could_not_verify
    verdict.problems                          # failed: the concrete problems (at least one)
    verdict.reason                            # could_not_verify: why (English, for logs, notes and cards)
    could_not_verify("RuntimeError: down")    # the exception / missing-tool / timeout paths

The schema (VERDICT_SCHEMA): "ok" is a boolean, "problems" a list of texts; a negative verdict names at least one
problem. Tolerated, because small models write them: "ok" as "false" / "no" / "0" / "true" / "yes" / "1", one problem
written as a string, problems as an object {what: why}, a bare list of problems (the failed verdict without its
wrapper). Anything else (no JSON, "ok" missing with no problems, "ok": "maybe", a negative verdict without a problem,
problems of another type) is could_not_verify, with the reason.
"""

from __future__ import annotations

from dataclasses import dataclass

PASSED, FAILED, COULD_NOT_VERIFY = "passed", "failed", "could_not_verify"
STATUSES = (PASSED, FAILED, COULD_NOT_VERIFY)
VERDICT_SCHEMA = {"type": "object", "required": ["ok", "problems"],
                  "properties": {"ok": {"type": "boolean"}, "problems": {"type": "array", "items": {"type": "string"}}}}
TRUE_WORDS = frozenset({"true", "yes", "ok", "1", "pass", "passed"})
FALSE_WORDS = frozenset({"false", "no", "0", "ko", "fail", "failed"})
MAX_REASON_CHARS = 200


@dataclass(frozen=True)
class Verdict:
    status: str
    problems: tuple[str, ...] = ()
    reason: str = ""

    @property
    def passed(self) -> bool:
        return self.status == PASSED

    @property
    def failed(self) -> bool:
        return self.status == FAILED

    @property
    def verified(self) -> bool:
        """A verdict was obtained (passed or failed); False = could not verify."""
        return self.status != COULD_NOT_VERIFY


def passed() -> Verdict:
    return Verdict(PASSED)


def failed(problems) -> Verdict:
    """A failed verdict; without a concrete problem it is not a verdict (could not verify)."""
    texts = tuple(str(p).strip() for p in problems or () if str(p).strip())
    return Verdict(FAILED, texts) if texts else could_not_verify("a negative verdict without any problem")


def could_not_verify(reason: str) -> Verdict:
    return Verdict(COULD_NOT_VERIFY, reason=" ".join(str(reason or "unknown reason").split())[:MAX_REASON_CHARS])


def exception_reason(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _boolean(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        return True if word in TRUE_WORDS else False if word in FALSE_WORDS else None
    return None


def _problems(value) -> list[str] | None:
    """The problems as texts; None when they are of a type a verdict cannot have."""
    if value is None:
        return []
    if isinstance(value, str):                    # one problem written as a string, not a list of letters
        return [value] if value.strip() else []
    if isinstance(value, dict):
        return [f"{key}: {text}" for key, text in value.items()]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item).strip()]
    return None


def validate_verdict(data) -> Verdict:
    """A decoded verdict checked against VERDICT_SCHEMA (with the tolerated shapes of the module docstring)."""
    if isinstance(data, list):                    # a bare list of problems: the failed verdict without its wrapper
        return failed(data) if data else could_not_verify("an empty list instead of a verdict")
    if not isinstance(data, dict):
        return could_not_verify("the answer has no JSON verdict")
    problems = _problems(data.get("problems"))
    if problems is None:
        return could_not_verify(f"'problems' is a {type(data.get('problems')).__name__}, not a list of texts")
    if "ok" not in data:
        return failed(problems) if problems else could_not_verify("the verdict has no 'ok'")
    ok = _boolean(data.get("ok"))
    if ok is None:
        return could_not_verify(f"'ok' is {str(data.get('ok'))[:40]!r}, not true or false")
    if ok and problems:                       # "ok": true with problems listed contradicts itself: never a pass
        return could_not_verify("the verdict says ok but lists problems: " + "; ".join(problems)[:200])
    return passed() if ok else failed(problems)


def parse_model_verdict(content: str) -> Verdict:
    """The verdict in a model's answer: JSON found in the text (fenced, whole, outermost {...}), then validated."""
    from engine.agents.review.findings import extract_json

    if not str(content or "").strip():
        return could_not_verify("empty answer")
    return validate_verdict(extract_json(str(content)))
