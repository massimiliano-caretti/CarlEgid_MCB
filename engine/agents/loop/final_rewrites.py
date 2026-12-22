"""
Final answers that a step note asks to write again, checked BEFORE the answer is saved (a live chat,
2026-10-23: "la mia CPU sta quasi al limite dei 100°C" got the self-numbers note, the model wrote a second
answer with "la CPU è a 62°C ... al 45%", and BOTH stayed in the chat, contradicting each other; the same with an
answer cut at "Ecco l'immagine generata:" and its full copy).

The checks are the loop's existing one-per-turn reminders, in their order:

  program      a program request that asks for a result, answered with no script run (program_run.py)
  pictures     a picture of the turn described beyond what the visual check saw, or never seen (visual_claims.py)
  ":" cut      the answer ends by announcing a next step it never made (common.truncation_nudge_due; an answer cut by
               the output limit, done_reason "length", keeps the old path: it is saved and completed, never lost)
  announced    its last sentence announces an immediate tool step ("Attivo ora le ricerche ...", "I'll search ...")
               and no tool was called (common.announced_step): CarlEgid makes the call when the turn tells which tool
               (harness_announced.py), else the reminder (the same one per turn as the ":" cut)
  capability   "I cannot X" / a delegation or a promise never made (capability_check.denial_note)
  search       "I searched" / "I'll search now" with no search that ran: CarlEgid searches (harness_search.py)
  live data    current data (today's weather, a price) whose values no tool of the turn returned: with no tool run, first
               one demand to call it (_live_demand); else the error is said instead (live_data_check.py; a second time
               the answer is replaced by the error)
  values       a price, percentage, time or duration of an answer that read the web, found in nothing read: one rewrite,
               then each is marked "not verified" (value_check.py)
  numbers      a number about itself the turn never read (self_numbers.note)
  uncertain    a city the turn marks UNCERTAIN stated as a fact: one rewrite, then the country (uncertain_place.py)
  his state    how he slept, stated with nothing of today behind it: one rewrite, then the sentence goes
               (owner_state_check.py)
  acronyms     a term of the person's expanded with no source in the turn (acronym_check.note: search it as written)
  sources      an article / study cited with a title, year or authors that no tool gave (source_check.note)
  citations    a label that is no source ("[da ricerca precedente]"), a [n] no tool gave, a name put under a [n] that
               does not hold it: one rewrite, then the labels and numbers go (citation_check.py)
  named        a method, model or paper presented as real that no source holds (search it as written, then say it
               is unverified, never non-existent), or a research question answered without a search
               (named_method_check.py, agent.named_method_check; at most two notes a turn)
  language     an answer in another language than the person's message (language_check.note)
  claims       a coding report claiming what the record contradicts ("all tests pass", the last run failed): one
               rewrite with the facts, then the review layer's correction block (claim_rewrite.py)
  delivery     an announced work that is not there (delivery_check.note)
  reading      a phrase with two readings recorded by the Intent Contract, acted on and never said: one rewrite
               asking for the line (reading_line.py, agent.readings)
  one gate     a part of the question left out, its gender denied, the person's sentence given back, non-words: the
               first hit, one rewrite for all of them (answer_gates.py)
  artifact     an artifact asked for by name, an answer with no artifact_publish and nothing CarlEgid can publish
               from it (answer_fallback.reminder): one reminder with the call to make
  failure      a turn ending on a failed tool with an answer that does not say so: one rewrite, then one line added by
               the code (failure_report.py; the check that also speaks to an empty answer)
  correction   an earlier answer of the chat that a result of the turn contradicts, noted when the result came and
               still not corrected: one line added by the code, quoting both (self_correction.py, SG-6)
  written for  a piece for other people: the "Written for" line first, set by the code when the answer lacks it or
               has it lower (written_for_line.py; no rewrite asked)

A hit withdraws the streamed answer (never saved, like the echo guard) and adds the note: the next answer REPLACES it,
unless it is a fragment of it (fragment(): the withdrawn answer is kept and the check's own fix applies).
A second self-number claim in the turn is not asked again: its sentences are removed (the deterministic last
resort, answer_rewrite.replace_streamed). Without a hit nothing changes: the answer is saved as before.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.agents.loop.answer_rewrite import replace_streamed, withdraw
from engine.agents.runs import turn_cost

logger = logging.getLogger("engine.agents.loop.agent_loop")      # the loop's own log lines keep their logger name


# A rewrite asked by a note that comes back as a scrap of the withdrawn answer (live 2026-11-04 00:16: a weather
# table withdrawn for one unsupported "23 %" came back as "23 %" alone, saved as the whole answer): at most
# FRAGMENT_WORDS words and at most FRAGMENT_SHARE of the withdrawn answer's. The withdrawn answer is kept, and the
# check that withdrew it applies its own fix the second time (values marked, sentences removed, ...)
FRAGMENT_WORDS = 12
LANGUAGE_NOTES = 2
FRAGMENT_SHARE = 0.25


def fragment(text: str, withdrawn: str) -> bool:
    """A scrap of the withdrawn answer: short, a small share of it, and every word of it already in it (a short new
    answer, "Non lo so.", is an answer, never a scrap)."""
    words, before = re.findall(r"\w+", str(text or "").lower()), re.findall(r"\w+", str(withdrawn or "").lower())
    return (bool(before) and len(words) <= FRAGMENT_WORDS and len(words) <= FRAGMENT_SHARE * len(before)
            and set(words) <= set(before))


# The withdrawn answer was never shown, so its correction is not news to the person (live 2026-11-19:
# "pianimetria" flagged as a non-word, and the rewrite opened by apologising that "planimetria" was an English word
# and should be "schema" in Italian, which is false and puzzling): every rewrite note ends with this
SILENT = (" The person never saw the answer above: write only the new answer, as the first one, without mentioning "
          "this note, the correction, the words corrected or any mistake of yours, and without apologising for it.")


# The withdrawn answer is never in the transcript, so a note that says "write the same answer again" reached the
# model with no answer to rewrite (live 2026-11-18: a misspelt word flagged as a non-word, the model saw only the
# note after the person's message and answered the note itself, apologising for a misunderstanding nobody had).
# The note carries the withdrawn answer
# (agent.rewrite_keeps_draft), at most DRAFT_CHARS of it, before the SILENT clause
DRAFT_CHARS = 2400
DRAFT = ("\nYour answer, withdrawn before the person saw it (it answered their last message; keep what was right "
         "and fix only what this note says):\n<<<\n{draft}\n>>>\n")


def _clipped(draft: str) -> str:
    text = str(draft or "").strip()
    return text if len(text) <= DRAFT_CHARS else text[:DRAFT_CHARS].rsplit(" ", 1)[0] + " ..."


def silent(note: str, draft: str = "") -> str:
    """A rewrite note with the withdrawn answer (when given) and the SILENT clause (once)."""
    if SILENT in note:
        return note
    held = DRAFT.format(draft=_clipped(draft)) if str(draft or "").strip() else ""
    return note.rstrip() + held + SILENT


def keeps_draft(loop: Any) -> bool:
    """agent.rewrite_keeps_draft (default on): the rewrite note shows the withdrawn answer."""
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "rewrite_keeps_draft", True))


def rewrite_note(loop: Any, note: str, draft: str) -> str:
    """The note a withdrawn answer is asked again with: the draft in it when the setting is on."""
    return silent(note, draft if keeps_draft(loop) else "")


async def _withdrawn(loop: Any, message_id: str, note: str, flag: str, reason: str, check: str = "") -> bool:
    setattr(loop, flag, True)
    turn_cost.mark(loop, check or flag)                  # what follows is this check's cost (measurement only)
    logger.info("%s: withdrawn, one reminder", reason)
    loop._trace.event("final_rewrite", reason, problem=True)
    if loop._config.stream_to_user:
        await withdraw(loop, message_id)
    loop.add_note(rewrite_note(loop, note, str(getattr(loop, "_reviewed_text", "") or "")))
    return True


async def _live_demand(loop: Any, turn: Any, message_id: str) -> tuple[bool, str]:
    """Live data with no tool run (a timetable, the weather by search): one demand to call the tool, before the claims
    of the answer are looked at (live_data_check.demand)."""
    from engine.agents.loop.live_data_check import demand

    note = demand(loop, turn.content or "")
    if not note:
        return False, message_id
    loop._reviewed_text = turn.content or ""             # the answer withdrawn here (its note shows it)
    return await _withdrawn(loop, message_id, note, "_live_noted", "Final answer gives live data: no tool"), message_id


async def announced_first(loop: Any, turn: Any, message_id: str) -> tuple[bool, str]:
    """
    An answer that announces a tool step it never made, when CarlEgid can tell which tool: the call is made at the
    next step (harness_announced.py). Run BEFORE the other claim checks (live 2026-10-24: "Attivo ora le ricerche
    per aggiornare la previsione meteo" was taken for a false claim and rewritten "without it": the answer then
    apologised instead of reading the weather). (True, id): withdrawn, the call scheduled; (False, id): nothing done.
    """
    from engine.agents.loop.common import announced_step
    from engine.agents.loop.harness_announced import schedule as run_announced, schedule_requested
    from engine.agents.loop.harness_show import schedule as run_shown

    if turn.done_reason != "length" and run_shown(loop, turn.content or ""):   # a file written, not shown: shown
        turn_cost.mark(loop, "shown")
        loop._trace.event("final_rewrite", "Final answer writes a file instead of showing it: CarlEgid shows it",
                          problem=True)
        if loop._config.stream_to_user:
            await withdraw(loop, message_id)
        return True, message_id
    from engine.agents.loop import results_asked
    if turn.done_reason != "length" and results_asked.schedule(loop):   # results asked, none read: the agent reads
        turn_cost.mark(loop, "results_asked")
        loop._trace.event("final_rewrite", "Results asked and no tool read them: CarlEgid starts the football agent",
                          problem=True)
        if loop._config.stream_to_user:
            await withdraw(loop, message_id)
        return True, message_id
    if loop._nudge_used or turn.done_reason == "length":
        return False, message_id
    from engine.agents.loop.offer_assent import schedule as run_offered
    if run_offered(loop):                                # "si" to an offer of the weather, then talk instead
        loop._nudge_used = True
        turn_cost.mark(loop, "offer_assent")
        if loop._config.stream_to_user:
            await withdraw(loop, message_id)
        return True, message_id
    step = announced_step(turn.content or "")
    # the step it announced, else the request's own tool it never called (the weather it said it could not read)
    if not (step and run_announced(loop, step)) and not schedule_requested(loop):
        return await _live_demand(loop, turn, message_id)
    loop._nudge_used = True
    turn_cost.mark(loop, "announced")
    loop._trace.event("final_rewrite", "Final answer announces a tool step it never made: CarlEgid makes it", problem=True)
    if loop._config.stream_to_user:
        await withdraw(loop, message_id)
    return True, message_id


def enabled_language(loop: Any) -> bool:
    from engine.agents.loop.language_check import enabled
    return enabled(getattr(getattr(loop, "_services", None), "settings", None))


async def review(loop: Any, turn: Any, message_id: str) -> tuple[bool, str]:
    """(True, id): withdrawn and a note asks again (the loop continues); (False, id): save it (id may be new)."""
    from engine.agents.loop.common import ANNOUNCED_NUDGE, TRUNCATION_NUDGE, announced_step, truncation_nudge_due

    if getattr(loop, "desk_turn", None) is not None:
        from engine.tools.desktop.desk_turn import plan_reply
        if plan_reply(loop):                             # a desktop request's plan: its steps ran, never withdrawn
            return False, message_id
    text = turn.content or ""
    withdrawn = str(getattr(loop, "_reviewed_text", "") or "")
    if withdrawn and fragment(text, withdrawn):          # the rewrite lost the answer: the first one comes back
        logger.info("The rewritten answer is a fragment of the withdrawn one: the withdrawn answer is kept")
        loop._trace.event("final_rewrite", "rewrite was a fragment: the withdrawn answer kept", problem=True)
        turn_cost.fallback(loop, "")
        text = withdrawn
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    loop._reviewed_text = text
    if getattr(loop, "artifact_intent", None) and not getattr(loop, "_artifact_noted", False):
        from engine.assistant.artifacts.answer_fallback import reminder
        note = reminder(loop, text)                      # an artifact asked for, "Fatto!" and no artifact_publish
        if note:
            return await _withdrawn(loop, message_id, note, "_artifact_noted",
                                    "Artifact turn answered without artifact_publish"), message_id
    if not getattr(loop, "_program_run_noted", False):
        from engine.agents.loop.program_run import note as program_note
        note = program_note(loop, text)                  # "falla in python" answered with a plan: nothing ran
        if note:
            return await _withdrawn(loop, message_id, note, "_program_run_noted",
                                    "Program request answered without running a program"), message_id
    if not getattr(loop, "_visual_claims_noted", False):
        from engine.agents.loop.visual_claims import note as visual_note
        note = visual_note(loop, text)                   # "luna, stelle, nevicata" of a picture nobody looked at
        if note:
            return await _withdrawn(loop, message_id, note, "_visual_claims_noted",
                                    "Final answer describes a picture beyond what the visual check saw"), message_id
    if not loop._nudge_used and turn.done_reason != "length" and text.strip() and truncation_nudge_due(
            text, turn.done_reason, bool(loop._agent_setting("truncation_nudge_length_only", True))):
        return await _withdrawn(loop, message_id, TRUNCATION_NUDGE, "_nudge_used",
                                "Final answer stops at a step it announced"), message_id
    if not loop._capability_noted:
        from engine.agents.loop.capability_check import denial_note
        note = denial_note(loop, text)
        if note:                                         # "I cannot open the webcam" with a tool for it: use it
            return await _withdrawn(loop, message_id, note, "_capability_noted",
                                    "Final answer refuses a capability the turn has a tool for"), message_id
    if not getattr(loop, "_absence_noted", False):
        from engine.agents.loop.absence_claims import note as absence_note
        note = absence_note(loop, text)                  # "Blender non installato" while which() finds it
        if note:
            return await _withdrawn(loop, message_id, note, "_absence_noted",
                                    "Final answer says a program or tool is missing although it is there"), message_id
    from engine.agents.loop import harness_search
    searched = harness_search.claimed(loop, text)
    if searched and harness_search.schedule_for(loop, searched):    # "ho cercato" / "I'll search", no search ran
        turn_cost.mark(loop, "search_claim")
        loop._trace.event("final_rewrite", "Final answer claims a search that never ran", problem=True)
        if loop._config.stream_to_user:
            await withdraw(loop, message_id)
        return True, message_id                        # CarlEgid runs web_search at the next step (run_call)
    step = "" if loop._nudge_used or turn.done_reason == "length" else announced_step(text)
    if step:                                             # "Attivo ora le ricerche ..." and no call: make it
        if (await announced_first(loop, turn, message_id))[0]:
            return True, message_id                      # CarlEgid makes the call itself at the next step
        return await _withdrawn(loop, message_id, ANNOUNCED_NUDGE.format(step=step.replace('"', "'")), "_nudge_used",
                                "Final answer announces a tool step it never made"), message_id
    from engine.agents.loop import live_data_check
    invented = live_data_check.invented(loop, text)
    if invented and not getattr(loop, "_live_noted", False):     # today's weather with no reading: say the error
        return await _withdrawn(loop, message_id, live_data_check.note(loop, invented), "_live_noted",
                                "Final answer gives current data no tool returned"), message_id
    if invented:                                         # again after the note: the error replaces the values
        text = live_data_check.fallback(loop)
        logger.info("Final answer invents current data again: replaced by the error")
        loop._trace.event("final_rewrite", "invented current data replaced by the error", problem=True)
        turn_cost.fallback(loop, "live")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    from engine.agents.loop import value_check
    values = value_check.values(loop, text)
    if values and not getattr(loop, "_values_noted", False):     # "pioggia al 60-70%" from titles with no forecast
        return await _withdrawn(loop, message_id, value_check.note(values), "_values_noted",
                                "Final answer gives values nothing read holds"), message_id
    if values:                                           # again after the note: each is marked, the rest stays
        text = value_check.marked(loop, text, values)
        loop._trace.event("final_rewrite", "unsupported values marked as not verified", problem=True)
        turn_cost.fallback(loop, "values")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    from engine.agents.loop import self_numbers
    note = self_numbers.note(loop, text)
    if note and not loop._numbers_noted:                 # "la mia CPU è a 98°C" with no reading in this turn
        return await _withdrawn(loop, message_id, note, "_numbers_noted",
                                "Final answer states a number about itself the turn never read"), message_id
    if note:                                             # again after the reminder: those sentences go
        stripped = self_numbers.without_unread(loop, text)
        if stripped.strip() and stripped != text:
            logger.info("Final answer states an unread number about itself again: the sentences are removed")
            loop._trace.event("final_rewrite", "unread numbers about itself removed", problem=True)
            turn_cost.fallback(loop, "numbers")
            message_id = await replace_streamed(loop, turn, message_id, stripped) if loop._config.stream_to_user \
                else message_id
            turn.content = stripped
    from engine.agents.loop import owner_state_check, uncertain_place
    hits = uncertain_place.stated(loop, turn.content or "")
    if hits and not getattr(loop, "_uncertain_noted", False):    # "Mi trovo a Roma", the city UNCERTAIN
        return await _withdrawn(loop, message_id, uncertain_place.note(hits), "_uncertain_noted",
                                "Final answer states an uncertain city as a fact"), message_id
    if hits:                                             # again after the note: the country in its place
        text = uncertain_place.without_cities(loop, turn.content or "", hits)
        loop._trace.event("final_rewrite", "uncertain city replaced by the country", problem=True)
        turn_cost.fallback(loop, "uncertain")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    sentences = owner_state_check.claims(loop, turn.content or "")
    if sentences and not getattr(loop, "_state_noted", False):   # "Hai dormito poco" from a memory of two weeks ago
        return await _withdrawn(loop, message_id, owner_state_check.note(sentences), "_state_noted",
                                "Final answer states his state from nothing of today"), message_id
    if sentences:                                        # again after the note: those sentences go
        text = owner_state_check.without_claims(turn.content or "", sentences)
        loop._trace.event("final_rewrite", "claim about his state removed", problem=True)
        turn_cost.fallback(loop, "state")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    from engine.agents.loop import trip_over
    trips, home_day = trip_over.claims(loop, turn.content or "")
    if trips and not getattr(loop, "_trip_noted", False):        # "il tuo viaggio" two days after he came home
        return await _withdrawn(loop, message_id, trip_over.note(trips, home_day), "_trip_noted",
                                "Final answer speaks of a trip that is over"), message_id
    if trips:
        text = trip_over.without_claims(turn.content or "", trips)
        loop._trace.event("final_rewrite", "a trip that is over removed", problem=True)
        turn_cost.fallback(loop, "trip")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    if not getattr(loop, "_acronym_noted", False):
        from engine.agents.loop.acronym_check import note as acronym_note
        note = acronym_note(loop, turn.content or "")
        if note:                                         # "JEV (Jump Execution Variable)": search it, never guess
            return await _withdrawn(loop, message_id, note, "_acronym_noted",
                                    "Final answer expands a term of the person's with no source"), message_id
    if not getattr(loop, "_source_noted", False):
        from engine.agents.loop.source_check import note as source_note
        note = source_note(loop, turn.content or "")
        if note:                                         # "un articolo recente: *Titolo* [1]" with no source at all
            return await _withdrawn(loop, message_id, note, "_source_noted",
                                    "Final answer cites a source no tool gave"), message_id
    from engine.agents.loop import citation_check
    cited = citation_check.found(loop, turn.content or "")
    if cited and not getattr(loop, "_citations_noted", False):   # "[da ricerca precedente]", Mamba put under [3]
        return await _withdrawn(loop, message_id, citation_check.note(cited), "_citations_noted",
                                "Final answer's citations do not match its sources"), message_id
    if cited and (text := citation_check.cleaned(loop, turn.content or "")) != turn.content:   # again: labels go
        loop._trace.event("final_rewrite", "invented citation labels removed", problem=True)
        turn_cost.fallback(loop, "citations")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    from engine.agents.loop.named_method_check import note as named_note
    note = named_note(loop, turn.content or "")          # "un approccio chiamato 'Equitable GNN'" with nothing behind
    if note:
        return await _withdrawn(loop, message_id, note, "_named_noted",
                                "Final answer presents a method no source holds, or a research answer unsearched"), \
            message_id
    # The language may be asked twice (LANGUAGE_NOTES): live 2026-11-04 00:07, the Italian rewrite was withdrawn by
    # another check and the next answer came back in English, saved as the language note was spent
    if int(getattr(loop, "_language_notes", 0) or 0) < LANGUAGE_NOTES:
        from engine.agents.loop.language_check import note as language_note
        note = language_note(loop, turn.content or "")
        if note:                                         # an English answer to an Italian message
            loop._language_notes = int(getattr(loop, "_language_notes", 0) or 0) + 1
            return await _withdrawn(loop, message_id, note, "_language_noted",
                                    "Final answer in another language than the person's"), message_id
    elif getattr(loop, "_language_noted", False) and enabled_language(loop):
        from engine.agents.loop.language_check import translated
        text = await translated(loop, turn.content or "")
        if text:                                         # the reminders spent, still another language: translated
            logger.info("Final answer still in another language after the reminders: translated")
            loop._trace.event("final_rewrite", "translated into the person's language", problem=True)
            turn_cost.fallback(loop, "language")
            message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
            turn.content = text
    from engine.agents.loop.claim_rewrite import due as claim_note
    note = claim_note(loop, turn)
    if note:                                             # "all tests pass" after a failed run_tests: once, the facts
        return await _withdrawn(loop, message_id, note, "_claims_noted",
                                "Final report makes a claim the evidence contradicts"), message_id
    from engine.agents.loop.coding_language import review as review_coding_language
    message_id = await review_coding_language(loop, turn, message_id)   # a coding report: its prose translated (T10)
    if not getattr(loop, "_delivery_noted", False):
        from engine.agents.loop.delivery_check import note as delivery_note
        note = delivery_note(loop, turn.content or "")
        if note:                                         # "ecco l'immagine" with no image (or a made-up file)
            return await _withdrawn(loop, message_id, note, "_delivery_noted",
                                    "Final answer announces a work it does not show"), message_id
    if not getattr(loop, "_reading_noted", False):
        from engine.agents.loop.reading_line import note as reading_note
        note = reading_note(loop, turn.content or "")    # a reading acted on, never said (agent.readings, off)
        if note:
            return await _withdrawn(loop, message_id, note, "_reading_noted",
                                    "Final answer drops the reading it acted on"), message_id
    if not getattr(loop, "_gate_noted", False):
        from engine.agents.loop.answer_gates import first
        note, reason = first(loop, turn.content or "")
        if note:
            return await _withdrawn(loop, message_id, note, "_gate_noted", reason,
                                    str(getattr(loop, "_gate_check", "") or "")), message_id
    from engine.agents.loop import failure_report
    failed = failure_report.unreported(loop, turn.content or "")
    if failed and not getattr(loop, "_failure_noted", False):    # create_document failed, the turn closes in silence
        return await _withdrawn(loop, message_id, failure_report.note(failed), "_failure_noted",
                                "Final answer does not say a tool failed"), message_id
    if failed:                                           # again after the note: one honest line by the code
        text = failure_report.closing(loop, turn.content or "", failed)
        loop._trace.event("final_rewrite", "the failed tool named by the code", problem=True)
        turn_cost.fallback(loop, "failure")
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    from engine.agents.loop import self_correction
    corrections = self_correction.owed(loop, turn.content or "")
    if corrections:                                      # an earlier answer a result contradicts, not corrected
        text = self_correction.closing(loop, turn.content or "", corrections)
        loop._trace.event("final_rewrite", "the earlier claim corrected by the code", problem=True)
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    if getattr(loop, "written_for", None) is not None:  # a piece for others: its line first (written_for_line.py)
        from engine.agents.loop.written_for_line import fixed as written_for_fixed
        text = written_for_fixed(loop, turn.content or "")
        if text != (turn.content or ""):
            loop._trace.event("final_rewrite", "the written-for line set by the code", problem=False)
            message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user \
                else message_id
            turn.content = text
    from engine.agents.loop import help_line
    if help_line.missing(loop, turn.content or ""):      # a betting answer keeps its help line (help_line.py)
        text = help_line.with_line(loop, turn.content or "")
        loop._trace.event("final_rewrite", "the gambling help line added by the code", problem=False)
        message_id = await replace_streamed(loop, turn, message_id, text) if loop._config.stream_to_user else message_id
        turn.content = text
    return False, message_id
