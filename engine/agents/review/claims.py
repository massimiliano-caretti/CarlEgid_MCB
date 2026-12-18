"""
Claim checker: the final report must say only what the evidence shows.

At the end of a coding turn (after the answer was streamed) the claims about tests, build and verification
are extracted from the final text ("all tests pass", "I ran the tests", "fixed", "verified", and the same
in Italian and a few other languages) and compared with the evidence of the turn (evidence_port.py):
  supported     the evidence shows it (e.g. the last test run, after the last change, passed)
  unsupported   no evidence (e.g. no test run, or tests run only BEFORE the last change)
  contradicted  the evidence says the opposite (e.g. the last test run failed)
A claim that the work is done ("I fixed it", "the task is complete") or that a file was changed ("Added half(x) to calc.py") is
contradicted when the request asked for a change and the project did not change (no_change.py).
Unsupported or contradicted claims produce a correction note, shown as a visible block under the answer and
stored with it (the text already streamed is never hidden).

The patterns below are multilingual user-facing data (what a model writes in its answer): keep every phrase
and add the equivalents of other languages to the same pattern. Matching is done on lower-cased sentences.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.agents.review.evidence_port import TurnEvidence
from engine.core.i18n import localization_fields, localized, msg

SUPPORTED, UNSUPPORTED, CONTRADICTED = "supported", "unsupported", "contradicted"

# Kinds of claims, most specific first (a sentence counts once, for the first kind that matches)
CLAIM_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("tests_pass", re.compile(
        r"\b(all|every|the|tutti i|i|gli|todos los|los|tous les|les|alle)?\s*(unit\s*)?tests?\b[^.\n]{0,40}?\b("
        r"pass(es|ed)?|passing|succeed(s|ed)?|green|are ok|ok\b|"
        r"passano|passati|superat[io]|vanno a buon fine|sono verdi|"
        r"pasan|pasaron|réussissent|passent|bestehen|bestanden)"
        r"|\b(nessun|zero|no)\s+tests?\s+(fallisc\w*|fails?|failing|failed)"
        r"|\b(suite|test suite)\b[^.\n]{0,30}\b(passes|passed|is green|passa|è verde)"
        r"|\btests?\s+superat[io]", re.IGNORECASE)),
    ("tests_ran", re.compile(
        r"\b(i|we)\s+(have\s+)?(ran|run|executed|re-?ran)\b[^.\n]{0,30}\btests?\b"
        r"|\b(ho|abbiamo)\s+(ri)?(eseguito|lanciato|fatto girare|avviato)\b[^.\n]{0,30}\btest"
        r"|\b(he|hemos)\s+ejecutado\b[^.\n]{0,30}\bpruebas|\bj'ai\s+(exécuté|lancé)\b[^.\n]{0,30}\btests"
        r"|\bich habe\b[^.\n]{0,30}\btests\b[^.\n]{0,20}\b(ausgeführt|laufen lassen)", re.IGNORECASE)),
    ("build_ok", re.compile(
        r"\b(the\s+)?(build|compilation)\s+(succeeds|succeeded|passes|passed|works|is ok|is green)"
        r"|\b(it\s+)?compiles\s+(fine|correctly|without errors|successfully)"
        r"|\b(compila|la build)\b[^.\n]{0,25}\b(correttamente|senza errori|va a buon fine|funziona|passa)", re.IGNORECASE)),
    ("verified", re.compile(
        r"\b(i|we)\s+(have\s+)?(verified|tested|confirmed|checked)\b(?![^.\n]{0,20}\b(manually|by reading)\b)"
        r"|\b(verified|tested) (that|it works|and it works)"
        r"|\b(ho|abbiamo)\s+(verificato|testato|controllato|provato)\b"
        r"|\b(verificato|testato)\s+(che|e funziona)"
        r"|\b(he|hemos)\s+(verificado|probado)|\bj'ai\s+(vérifié|testé)|\bich habe\b[^.\n]{0,20}\b(geprüft|getestet)"
        r"|\b(now\s+)?(it\s+)?works\s+(correctly|as expected|now)\b|\bora funziona\b|\bfunziona (correttamente|ora)\b",
        re.IGNORECASE)),
    ("fixed", re.compile(
        r"\b(i|we)\s+(have\s+)?(fixed|resolved|solved)\b|\b(the\s+)?(bug|issue|problem|error)\s+(is|has been|was)\s+"
        r"(fixed|resolved|solved)|\bis now fixed\b"
        r"|\b(ho|abbiamo)\s+(risolto|corretto|sistemato|fixato)\b|\b(bug|problema|errore)\s+(è\s+)?(stato\s+)?"
        r"(risolto|corretto|sistemato)\b"
        r"|\b(he|hemos)\s+(corregido|arreglado|solucionado)|\bj'ai\s+(corrigé|résolu)|\bich habe\b[^.\n]{0,20}\b(behoben|korrigiert)",
        re.IGNORECASE)),
    # The work declared finished (live 2026-11-07: "Codice scritto: ✅ Completo" with 0 of 29 tests
    # passing): judged like "fixed" - the final code must have been run or tested and not be failing
    ("complete", re.compile(
        r"(?:✅|✔️?|☑️?)\s*(?:complet\w*|fatto|finit[oa]|pronto|done|ready|finished|ok\b)"
        r"|\b(?:è|e'|sono|is|are|it's|everything is|tutto è)\s+(?:ora\s+|now\s+|già\s+|already\s+)?"
        r"(?:complet[oaie]|completat[oaie]|terminat[oaie]|finit[oaie]|pront[oaie]|complete|completed|finished|done|ready)\b"
        r"|\b(?:ho|abbiamo)\s+(?:(?:già|appena)\s+)?(?:completato|finito|terminato|ultimato)\b"
        r"|\b(?:i|we)\s+(?:have\s+)?(?:already\s+|just\s+)?(?:completed|finished)\s+(?:the|it|all|everything|this)\b"
        r"|\b(?:implementazione|lavoro|compito|task|implementation|work)\s+(?:è\s+|is\s+)?"
        r"(?:completat[oa]|terminat[oa]|complete|completed|done|finished)\b",
        # A bare "Done." is not a claim: with nothing changed the final gate's no-change check (no_change.py) catches it
        re.IGNORECASE)),
    # A file changed, by the answer's word ("Changed `totals.py`: ...", "Added half(x) to calc.py", "Ho modificato..."):
    # judged only against whether the project changed at all (no_change.py); last, so the kinds above go first
    ("changed", re.compile(
        r"^(?:i\s+|we\s+)?(?:have\s+|'ve\s+)?(?:changed|added|updated|modified|edited|renamed|moved|replaced|removed|"
        r"created|implemented|refactored|rewrote|rewritten|wrote|introduced|applied)\b"
        r"|\b(?:i|we)\s+(?:have\s+|'ve\s+)?(?:changed|added|updated|modified|edited|renamed|moved|replaced|removed|"
        r"created|implemented|refactored|rewrote|wrote|introduced|applied)\b"
        r"|^(?:ho\s+|abbiamo\s+)?(?:modificato|aggiunto|aggiornato|rinominato|spostato|sostituito|rimosso|creato|"
        r"implementato|riscritto|scritto|introdotto|applicato)\b"
        r"|\b(?:ho|abbiamo)\s+(?:modificato|aggiunto|aggiornato|rinominato|spostato|sostituito|rimosso|creato|"
        r"implementato|riscritto|scritto|introdotto|applicato)\b", re.IGNORECASE)),
]
# A sentence with these is not an assertion of success (negated, conditional, advice, a question)
NOT_AN_ASSERTION = re.compile(
    r"\b(not|n't|never|no longer|without|cannot|could not|couldn't|unable|should|could|would|might|may|please|"
    r"try|to verify|to check|make sure|you can|run the tests to|if\b|unless|once you|"
    r"non|mai|senza|dovresti|potresti|puoi|prova|per verificare|assicurati|se\b|"
    r"no he|pas|nicht|kein)\b|\?\s*$", re.IGNORECASE)
# A claim about the WHOLE suite ("all tests pass", "tutti i test passano", "the entire suite is green"): it needs a
# full-suite run after the last change; a passing targeted run supports it only for the tests it ran
UNIVERSAL_CLAIM = re.compile(
    r"\b(all|every|entire|whole|full|tutti|tutte|intera|completa|todos|todas|tous|toutes|alle|sämtliche|gesamte)\b"
    r"|\bsuite\b", re.IGNORECASE)
CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE = re.compile(r"`[^`\n]*`")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")
MAX_CLAIMS = 8
MAX_CHANGE_CLAIMS = 3


@dataclass
class Claim:
    kind: str
    sentence: str
    status: str = SUPPORTED
    note: dict = field(default_factory=dict)     # {"text", "key", "params"}: the correction (localizable)

    def to_dict(self) -> dict:
        return asdict(self)


def _in_language(note: dict, language: str | None) -> str:
    """A claim's note ({text, key, params}) in the interface language (its English text without a key)."""
    key = note.get("key")
    if not key:
        return str(note.get("text", ""))
    try:
        return localized(msg(key, **dict(note.get("params") or {})), language)
    except (KeyError, IndexError, ValueError):            # a template whose parameters changed: the stored text
        return str(note.get("text", ""))


@dataclass
class ClaimReport:
    claims: list[Claim] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)      # more report notes (e.g. requirements still unmet)

    @property
    def corrections(self) -> list[Claim]:
        return [c for c in self.claims if c.status != SUPPORTED]

    def correction_block(self, language: str | None = None) -> str:
        """Markdown block appended under the answer, in the interface language (stored as written: translated here)."""
        notes = []
        for claim in self.corrections:
            text = _in_language(claim.note, language)
            if text and text not in notes:
                notes.append(text)
        notes += [text for text in (localized(item, language) for item in self.extra) if text and text not in notes]
        if not notes:
            return ""
        title = localized(msg("Automatic check of the report"), language)
        return f"> **{title}**\n" + "\n".join(f"> - {note}" for note in notes)


def sentences(text: str) -> list[str]:
    """Prose sentences of the answer: code blocks and inline code removed."""
    prose = INLINE_CODE.sub(" ", CODE_FENCE.sub(" ", text or ""))
    result = []
    for piece in SENTENCE_SPLIT.split(prose):
        piece = piece.strip(" \t-*>#|")
        if 3 <= len(piece) <= 400:
            result.append(piece)
    return result


def extract_claims(text: str) -> list[Claim]:
    claims: list[Claim] = []
    for sentence in sentences(text):
        for kind, pattern in CLAIM_PATTERNS:
            match = pattern.search(sentence)
            if match:
                # "Ho già completato il sistema senza PyTorch" still asserts completion. Negation/advice BEFORE
                # the predicate cancels it; "without / non richiede" after that predicate describes the solution.
                if NOT_AN_ASSERTION.search(sentence) and (kind != "complete" or
                                                         NOT_AN_ASSERTION.search(sentence[:match.start()])):
                    continue
                if kind != "changed" or sum(c.kind == "changed" for c in claims) < MAX_CHANGE_CLAIMS:
                    claims.append(Claim(kind, sentence[:240]))
                break
        if sum(c.kind != "changed" for c in claims) >= MAX_CLAIMS:      # "changed" ones never crowd the others out
            break
    return claims


def _note(text) -> dict:
    return {"text": str(text), **localization_fields(text)}


def _failing_list(evidence: TurnEvidence) -> str:
    run = evidence.last_run
    names = (run.failing if run else []) or evidence.regressions
    return ", ".join(names[:4]) if names else "see the test output"


def _fresh_full_run(evidence: TurnEvidence):
    """The last run of the whole suite after the last change (None when only targeted runs were made)."""
    runs = [r for r in evidence.test_runs if r.after_last_edit and r.full_suite is not False]
    return runs[-1] if runs else None


def _no_tests_note() -> dict:
    return _note(msg("Not verified: the test run executed no tests."))


# Claims that the request's change was made: contradicted when a change was asked and the project did not change
NO_CHANGE_KINDS = {"fixed", "complete", "changed"}
# Claims of a working result: contradicted by a property check that failed (engine/coding/verification/properties/)
PROPERTY_CLAIMS = {"fixed", "verified", "complete"}


def judge(claim: Claim, evidence: TurnEvidence) -> Claim:
    """Sets status and correction of one claim from the evidence."""
    run = evidence.last_run
    if claim.kind in NO_CHANGE_KINDS and getattr(evidence, "project_changed", None) is False \
            and (claim.kind == "changed" or getattr(evidence, "change_requested", False)):
        claim.status, claim.note = CONTRADICTED, _note(msg("No file was changed"))
        return claim
    if claim.kind == "changed":
        return claim                                 # a change was made (or it cannot be told): nothing more to judge
    if claim.kind in PROPERTY_CLAIMS and getattr(evidence, "property_failures", None):
        claim.status, claim.note = CONTRADICTED, _note(msg(      # a requirement run against the code failed (LAB-3)
            "A requirement fails when the code runs: {items}", items="; ".join(evidence.property_failures[:3])))
        return claim
    if claim.kind == "tests_ran":
        if not evidence.tests_run:
            claim.status, claim.note = UNSUPPORTED, (_no_tests_note() if evidence.empty_runs else _note(
                msg("Not verified: no tests were run in this turn.")))
        return claim
    if claim.kind == "tests_pass":
        if run is None:
            claim.status, claim.note = UNSUPPORTED, (_no_tests_note() if evidence.empty_runs else _note(
                msg("Not verified: no tests were run in this turn.")))
        elif not run.ok:
            claim.status, claim.note = CONTRADICTED, _note(msg(
                "{count} tests still fail: {tests}", count=run.failures or 1, tests=_failing_list(evidence)))
        elif evidence.regressions:
            claim.status, claim.note = CONTRADICTED, _note(msg(
                "{count} tests still fail: {tests}", count=len(evidence.regressions), tests=", ".join(evidence.regressions[:4])))
        elif not run.after_last_edit:
            claim.status, claim.note = UNSUPPORTED, _note(msg("Not verified: tests were not run after the last change."))
        elif UNIVERSAL_CLAIM.search(claim.sentence):
            _judge_whole_suite(claim, evidence, run)
        return claim
    # fixed / verified / build_ok: the final code must have been exercised and not be failing
    if run is not None and run.after_last_edit and not run.ok:
        claim.status, claim.note = CONTRADICTED, _note(msg(
            "{count} tests still fail: {tests}", count=run.failures or 1, tests=_failing_list(evidence)))
    elif getattr(evidence, "last_execution_failure", None):
        claim.status, claim.note = CONTRADICTED, _note(msg(
            "Note: {tool} failed ({error}), so that step was not done.", **evidence.last_execution_failure))
    elif not evidence.verified_after_last_change:
        if evidence.tests_run:
            claim.status, claim.note = UNSUPPORTED, _note(msg("Not verified: tests were not run after the last change."))
        else:
            claim.status, claim.note = UNSUPPORTED, _note(msg(
                "Not verified: the code was not run or tested after the last change."))
    elif claim.kind in ("fixed", "verified") and evidence.edits and not evidence.tests_run:
        # A change declared done with ZERO test results: the code was only run (a script, a command), and a script the
        # model wrote itself proves little (bench v1/07: a self-test without the failing input, a false "done")
        claim.status, claim.note = UNSUPPORTED, _note(msg(
            "Not verified: no test checked the change (the code was only run, not tested)."))
    return claim


def _judge_whole_suite(claim: Claim, evidence: TurnEvidence, run) -> None:
    """"All tests pass": the whole suite must have run (and passed) after the last change."""
    if evidence.full_suite_status == "passed":
        return
    full = _fresh_full_run(evidence)
    if evidence.full_suite_status == "failed" or (full is not None and not full.ok):
        failing = (full.failing if full is not None and full.failing else []) or evidence.regressions
        claim.status, claim.note = CONTRADICTED, _note(msg(
            "The full test suite fails after the last change: {tests}",
            tests=", ".join(failing[:4]) if failing else "see the test output"))
    elif full is None:
        targeted = sum(r.passed for r in evidence.test_runs if r.after_last_edit and r.ok)
        claim.status, claim.note = UNSUPPORTED, _note(msg(
            "Supported only for {count} targeted tests: the full test suite was not run after the last change.",
            count=targeted or run.passed))


def check_claims(text: str, evidence: TurnEvidence) -> ClaimReport:
    return ClaimReport([judge(claim, evidence) for claim in extract_claims(text)])


# Rule given to the model (coding prompt and fix notes): report only what the evidence shows
HONEST_REPORT_RULE = (
    "Report only what the evidence shows: write that tests pass only if run_tests passed AFTER your last change; "
    "if you did not run them, or they still fail, say so plainly. Your report is checked against the test log."
)

# Claims that assert the task is done (the kinds above): "I ran the tests" alone is not a claim of success
DONE_CLAIMS = {"tests_pass", "fixed", "verified", "build_ok", "complete"}


def claims_state(claims: ClaimReport | None) -> dict | None:
    """
    The claim-check outcome kept in the task state (part "claims"; the benchmark reads it): claimed_done = the
    final report asserts success (tests pass, fixed, verified, build ok), whatever the evidence says; verified = it
    does AND every such claim is supported by the evidence (never with zero test results: claims.judge).
    """
    if claims is None:
        return None
    rows = [{"kind": c.kind, "status": c.status, "sentence": c.sentence[:160]} for c in claims.claims]
    done = [c for c in claims.claims if c.kind in DONE_CLAIMS]
    return {"claimed_done": bool(done), "verified": bool(done) and all(c.status == "supported" for c in done),
            "supported": sum(1 for c in claims.claims if c.status == "supported"),
            "unsupported": sum(1 for c in claims.claims if c.status == "unsupported"),
            "contradicted": sum(1 for c in claims.claims if c.status == "contradicted"),
            "claims": rows[:8]}
