"""
Grounded document answers: every sentence of an answer built on the user's documents must be backed by an excerpt.

The idea of the claims checker (engine/agents/review/claims.py) applied to document QA: after the answer was
streamed, its prose sentences are compared with the excerpts the turn actually retrieved (search_documents results
and the excerpts put in the context automatically). Cheap and model-free:
  - every number, code or ID in the sentence must appear in some excerpt (a wrong figure is the typical
    hallucination of document QA);
  - and what the excerpts SAY, not only their words (engine/knowledge/claim_support.py, Q16-RAG-a): a number next to
    what the sentence ties it to and with the same unit, a date the excerpts give, a name next to the sentence's
    numbers and codes, no negation reversed against the closest excerpt sentence;
  - the content words of the sentence must be largely covered by one excerpt (prefix match tolerates inflections);
  - sentences that fail the lexical test get one more chance with the embedding model (one batched call), so a
    paraphrase or an answer in another language than the documents is not flagged; without embeddings, lexical
    failures are flagged only when the answer clearly shares the documents' wording.
  - with knowledge.claim_nli (RAG-NLI, OFF by default): the sentences not flagged yet are read with their closest
    excerpt sentences by a multilingual NLI model on the CPU (engine/knowledge/claim_nli.py, one batched request per
    answer); a contradicted one is flagged too (a name swapped for another one of the documents). It never removes a
    flag; when it cannot run the check is as before and its reason is recorded (GroundingReport.nli).
Unsupported sentences produce a short note APPENDED as its own message after the answer (the streamed text is
never edited: prefix-cache safe, like the correction block of the claim checker). Only for document-QA turns.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

import numpy as np

from engine.agents.review.claims import sentences
from engine.knowledge import claim_support
from engine.knowledge.retrieval import STOPWORDS, WORD
from engine.security.guards.injection_guard import CLOSE_MARK
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

HIT_HEADER = re.compile(r"^\[(\d+)\] (.+?)(?: \(relevance [\d.]+\)| — relevance [\d.]+)\s*$", re.MULTILINE)
CITATION = re.compile(r"\[(\d{1,2})\]")
PATHLIKE = re.compile(r"(?:~|/|[A-Za-z]:\\)[^\s()\[\]]+")
NUMBER_OR_CODE = re.compile(r"\b(?=[\w./-]*\d)[\w./-]*\w\b")
# Statements about the absence of information, questions to the user, offers: not claims about the documents
NO_CLAIM = re.compile(
    r"\b(not (found|mentioned|specified|stated)|no (information|mention)|do(es)? not (say|mention|specify)|"
    r"couldn't find|could not find|i did not find|let me know|would you like|do you want|"
    r"non (ho trovato|trovo|è indicat|viene indicat|menziona|specifica)|nessuna (informazione|menzione)|vuoi che|"
    r"no (he encontrado|se menciona)|je n'ai pas trouvé|nicht gefunden|não encontrei)\b", re.IGNORECASE)
MIN_WORDS = 5
MAX_SENTENCES = 25
MAX_FLAGGED_SHOWN = 3
LEXICAL_COVERAGE = 0.5
EMBEDDING_SUPPORT = 0.72
PREFIX_CHARS = 5


@dataclass
class Excerpt:
    number: int
    citation: str
    text: str


@dataclass
class GroundingReport:
    checked: int = 0
    unsupported: list[str] = field(default_factory=list)
    nli: str = ""                     # the NLI stage (knowledge.claim_nli): "" off, "on: ...", "skipped: why"
    nli_verdicts: dict[str, str] = field(default_factory=dict)    # sentence -> contradicted | unsupported

    def note(self) -> str:
        """Markdown block appended under the answer (English, like the claim checker's correction block)."""
        if not self.unsupported:
            return ""
        shown = [f"> - \"{text[:160]}{'…' if len(text) > 160 else ''}\"" for text in self.unsupported[:MAX_FLAGGED_SHOWN]]
        more = len(self.unsupported) - len(shown)
        tail = [f"> - … and {more} more"] if more > 0 else []
        return ("> **Document check**: these statements are not backed by the excerpts found in your documents; "
                "verify them before relying on them.\n" + "\n".join(shown + tail))


def parse_excerpts(texts: list[str]) -> list[Excerpt]:
    """Excerpts of search_documents results and of the automatic documents section ([n] citation ... text)."""
    excerpts: list[Excerpt] = []
    for text in texts:
        matches = list(HIT_HEADER.finditer(text or ""))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            body = text[match.end():end].replace(CLOSE_MARK, "").strip()     # the last excerpt ends the fence
            if body:
                excerpts.append(Excerpt(int(match.group(1)), match.group(2).strip(), body))
    return excerpts


def _words(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if len(w) >= 3 and w not in STOPWORDS and not w.isdigit()]


NUMERIC = re.compile(r"[\d.,/:'-]+")
DIGITS = re.compile(r"\d+")


def _numbers(text: str) -> set[str]:
    """Numbers and codes of a text as comparable keys: digit runs of numbers and dates (formats differ), codes whole."""
    keys: set[str] = set()
    for match in NUMBER_OR_CODE.finditer(text):
        token = match.group(0).lower().strip(".-/")
        if NUMERIC.fullmatch(token):
            keys |= {run.lstrip("0") or "0" for run in DIGITS.findall(token) if len(run) >= 2}
        else:
            keys.add(token)
    return keys


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())


def _coverage(words: list[str], excerpt_words: set[str], prefixes: set[str]) -> float:
    if not words:
        return 1.0
    hits = sum(1 for w in words if w in excerpt_words or w[:PREFIX_CHARS] in prefixes)
    return hits / len(words)


def checkable_sentences(answer: str) -> list[str]:
    """Prose sentences that state something (citations and paths removed for the check)."""
    result = []
    for sentence in sentences(answer):
        if sentence.endswith("?") or NO_CLAIM.search(sentence):
            continue
        core = PATHLIKE.sub(" ", CITATION.sub(" ", sentence))
        if len(core.split()) < MIN_WORDS or len(_words(core)) < 2:
            continue
        result.append(sentence)
        if len(result) >= MAX_SENTENCES:
            break
    return result


async def check_grounding(answer: str, excerpts: list[Excerpt], embed=None, nli=None) -> GroundingReport:
    """
    Sentences of the answer not backed by any excerpt. embed: async (texts) -> vectors, optional (paraphrases,
    other languages); nli: the NLI scorer of engine/knowledge/claim_nli.py (knowledge.claim_nli), optional: it reads
    the sentences the other checks passed and may flag more of them, never fewer. Never raises.
    """
    claims = checkable_sentences(answer)
    report = GroundingReport(checked=len(claims))
    if not claims or not excerpts:
        return report
    corpus = [_normalized(e.text) for e in excerpts]
    everything = " ".join(corpus) + " " + " ".join(_normalized(e.citation) for e in excerpts)
    known_numbers = _numbers(everything) | {run.lstrip("0") or "0" for run in DIGITS.findall(everything)}
    excerpt_words = [set(_words(e.text + " " + e.citation)) for e in excerpts]
    excerpt_prefixes = [{w[:PREFIX_CHARS] for w in words} for words in excerpt_words]
    views, known = claim_support.views_of([e.text + "\n" + e.citation for e in excerpts])
    lexical_failures: list[int] = []
    numbers_wrong: set[int] = set()
    supported_lexically = 0
    for index, sentence in enumerate(claims):
        core = PATHLIKE.sub(" ", CITATION.sub(" ", sentence))
        if any(number not in known_numbers and (number.isdigit() or number not in everything) for number in _numbers(core)):
            numbers_wrong.add(index)
            continue
        words = _words(core)
        best = max(_coverage(words, excerpt_words[i], excerpt_prefixes[i]) for i in range(len(excerpts)))
        # what the excerpts SAY, not only their words: a number, date or name out of place, a negation reversed
        if claim_support.unsupported_reason(core, views, known, best >= LEXICAL_COVERAGE):
            numbers_wrong.add(index)
            continue
        if best >= LEXICAL_COVERAGE:
            supported_lexically += 1
        else:
            lexical_failures.append(index)
    rescued: set[int] = set()
    if lexical_failures and embed is not None:
        try:
            texts = [claims[i] for i in lexical_failures] + [e.text[:1500] for e in excerpts]
            vectors = np.asarray(await embed(texts), dtype=np.float32)
            vectors /= np.linalg.norm(vectors, axis=1, keepdims=True) + 1e-9
            claim_vectors, excerpt_vectors = vectors[:len(lexical_failures)], vectors[len(lexical_failures):]
            similarity = claim_vectors @ excerpt_vectors.T
            rescued = {lexical_failures[row] for row in range(len(lexical_failures))
                       if float(similarity[row].max()) >= EMBEDDING_SUPPORT}
        except Exception as exc:
            logger.info("Grounding check without embeddings: %s", exc)
            embed = None
    if embed is None and supported_lexically < max(1, len(claims) // 3):
        # The answer does not share the excerpts' wording (another language, paraphrase): lexical failures are
        # weak evidence without embeddings; only wrong numbers/codes are flagged
        lexical_failures = []
    nli_found: dict[int, str] = {}
    if nli is not None:                 # RAG-NLI: more evidence on the sentences not flagged yet
        from engine.knowledge import claim_nli

        cores = [(i, PATHLIKE.sub(" ", CITATION.sub(" ", claims[i]))) for i in range(len(claims))
                 if i not in numbers_wrong]
        nli_found, report.nli = await claim_nli.check_claims(cores, views, nli)
        report.nli_verdicts = {claims[i]: verdict for i, verdict in nli_found.items()}
    flagged = sorted(numbers_wrong | {i for i in lexical_failures if i not in rescued} | set(nli_found))
    report.unsupported = [claims[i] for i in flagged]
    return report


def turn_excerpt_texts(loop, documents_section: str = "") -> list[str]:
    """The excerpts the turn retrieved: successful search_documents results and the automatic documents section."""
    texts = [documents_section] if documents_section else []
    for (name, ok), output in zip(getattr(loop, "tool_log", []) or [], getattr(loop, "tool_outputs", []) or []):
        if name == "search_documents" and ok and output:
            texts.append(str(output))
    return texts


def is_document_answer(loop, documents_section: str, final_text: str) -> bool:
    """A document-QA turn: search_documents returned excerpts, or the answer cites the automatic excerpts."""
    if any(name == "search_documents" and ok for name, ok in getattr(loop, "tool_log", []) or []):
        return True
    if not documents_section:
        return False
    if CITATION.search(final_text or ""):
        return True
    return any(excerpt.citation.split(" (")[0] in (final_text or "") for excerpt in parse_excerpts([documents_section]))


DOCUMENTS_ONLY_NO_EXCERPT_NOTE = ("> **Documents only**: this answer is not based on your documents: no excerpt was searched or "
                                  "found. Ask with more detail, or turn the switch off to allow general knowledge.")
REVISED_ANSWER_TITLE = "> **Revised answer** (document check)"
REGENERATE_PROMPT = (
    "Rewrite the answer below using ONLY the excerpts. Keep every statement the excerpts support, with its [n]; for each "
    "of the unsupported statements listed, remove it or say that it is not found in the documents. Keep the language of "
    "the answer. Reply with the rewritten answer only.\n\nExcerpts:\n{excerpts}\n\nAnswer:\n{answer}\n\n"
    "Unsupported statements:\n{unsupported}")


async def _append_assistant_note(emit, transcript, model_name: str, text: str) -> None:
    """A note after the answer as a message of its own (the streamed text is never edited: prefix-cache contract)."""
    from engine.core import stream_events
    from engine.core.ids import new_id

    if transcript is None:
        return
    message_id = new_id()
    await emit(stream_events.message_start(message_id, model_name))
    await emit(stream_events.token(text))
    saved = transcript.add_assistant(text, "", [], model_name, message_id)
    await emit(stream_events.message_end(saved))


async def regenerate_grounded(services: ModelAccess, model_name: str, final_text: str, excerpts: list[Excerpt], report: GroundingReport) -> str:
    """One more model call that rewrites the answer without its unsupported statements ("" when it fails)."""
    prompt = REGENERATE_PROMPT.format(
        excerpts="\n\n".join(f"[{e.number}] {e.citation}\n{e.text[:1500]}" for e in excerpts[:12]),
        answer=final_text[:6000], unsupported="\n".join(f"- {sentence}" for sentence in report.unsupported))
    try:
        reply = await services.ollama.chat(model_name, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0})
    except Exception as exc:
        logger.info("Grounded regeneration skipped: %s", exc)
        return ""
    return str((reply or {}).get("content") or "").strip()


async def check_document_answer(services: ModelAccess, loop, documents_section: str, final_text: str, model_name: str, emit,
                                transcript=None, documents_only: bool = False) -> GroundingReport | None:
    """
    End of a document-QA turn: flags the unsupported sentences with a note appended after the answer. In "documents
    only" mode the check always runs, an answer with no excerpt at all is flagged as not based on the documents
    (unless it says so itself), and with knowledge.grounding_regenerate a revised answer follows the note.
    """
    from engine.agents.modes.documents_only import says_not_found

    try:
        settings = getattr(services.settings, "knowledge", None)
        if settings is not None and not getattr(settings, "grounding_check", True) and not documents_only:
            return None
        if getattr(loop, "closed_by_system", False) or not final_text:
            return None
        excerpts = parse_excerpts(turn_excerpt_texts(loop, documents_section))
        if documents_only and not excerpts:
            if not says_not_found(final_text):
                await _append_assistant_note(emit, transcript, model_name, DOCUMENTS_ONLY_NO_EXCERPT_NOTE)
            return GroundingReport()
        if not excerpts or (not documents_only and not is_document_answer(loop, documents_section, final_text)):
            return None
        model = services.settings.memory.embedding_model

        async def embed(texts):
            return await services.ollama.embed(model, texts)

        nli, skipped = None, ""
        if settings is not None and getattr(settings, "claim_nli", False):     # RAG-NLI: imported only when on
            from engine.knowledge import claim_nli

            nli, skipped = await asyncio.to_thread(claim_nli.worker_for, services.settings)
        report = await check_grounding(final_text, excerpts, embed, nli)
        if skipped:
            report.nli = f"skipped: {skipped}"
        note = report.note()
        if note:
            logger.info("Document check: %d of %d sentences not backed by the excerpts%s", len(report.unsupported),
                        report.checked, f" (NLI: {len(report.nli_verdicts)})" if report.nli_verdicts else "")
            await _append_assistant_note(emit, transcript, model_name, note)
            if settings is not None and getattr(settings, "grounding_regenerate", False):
                revised = await regenerate_grounded(services, model_name, final_text, excerpts, report)
                if revised:
                    await _append_assistant_note(emit, transcript, model_name, f"{REVISED_ANSWER_TITLE}\n\n{revised}")
        return report
    except Exception as exc:                                   # an extra: the answer stays as it is
        logger.warning("Document grounding check failed: %s", exc)
        return None
