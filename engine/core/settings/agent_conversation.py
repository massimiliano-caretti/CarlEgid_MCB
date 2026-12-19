"""
Settings of the continuity of a live conversation (2026-10-16): no greeting again at every answer of a chat that is
still going on; CarlEgid's configured grammatical gender in an Italian answer (gender_agreement_fix); a tool call
written as its bare arguments (recover_args_only_calls); plain talk in personal chats (plain_conversation). A base
class of AgentSettings (agent.py), so they are read as
`settings.agent.<name>` like every other agent setting (engine/agents/chat/continuity.py).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ConversationContinuitySettings:
    # conversation_continuity: when the previous exchange of THIS conversation was less than
    # conversation_continuity_minutes before the person's new message (the real timestamps of the messages), the turn
    # gets one line "You are in the middle of a conversation (the last exchange was N min ago): do not greet again,
    # just continue." -- in the time orientation of the turn note (the
    # cached prefix is untouched). Never coding or plan turns; a message that itself opens with a greeting gets no
    # line. False = the prompts as before, byte-identical
    conversation_continuity: bool = False
    conversation_continuity_minutes: float = 30.0
    # escalation_carry_over (2026-11-20): a chat handed to a bigger model starts its next coding turns on it for 3 h
    # (engine/coding/assist/carry_over.py). False = every turn starts on the chosen model again
    escalation_carry_over: bool = True
    # trim_repeat_greeting: in the same case, the final answer of a conversation turn (never coding, plan or a
    # delegated run) that OPENS with a greeting ("Ciao Alex! ...", "Hi! ...") loses only that leading greeting;
    # the delivered and saved answer are the trimmed one (engine/agents/loop/answer_rewrite.py). False = as before
    trim_repeat_greeting: bool = False
    # gender_agreement_fix: with assistant_gender feminine, the final answer of a personal conversation turn (never
    # coding, plan or a delegated run) gets CarlEgid's Italian masculine self-references made feminine, conservatively:
    # a closed list of adjectives / participles right after "sono", "mi sento", "mi sono" (and "me stesso"), never in
    # quotes or code (engine/assistant/style/gender_agreement.py). False = as before
    gender_agreement_fix: bool = False
    # recover_args_only_calls: the final answer of a conversation turn (never coding, plan or a delegated run) that
    # holds exactly one JSON object whose keys are a complete, valid argument set of EXACTLY ONE tool offered in the
    # turn (and the person did not ask for JSON or code) runs it as that tool's call through the normal path
    # (validation, permissions, audit); the block leaves the visible answer and the model answers with the result
    # (engine/agents/loop/args_only_calls.py; the case of 2026-10-16: a news search written as its arguments only).
    # False = as before, byte-identical
    recover_args_only_calls: bool = False
    # plain_conversation (the owner's decisions A and B1-B4 of 2026-10-18): in the owner's PERSONAL conversation turns
    # only (never coding, plan, a custom agent, autonomous or a network user) plain spoken words, about as long as his
    # message, no analogy by default, no image or phrase twice, no ritual closing question (a trailing "how are you?
    # / and you?" is removed), the user's interests never told as CarlEgid's (the self-claim check's owner_interest).
    # Adds RULES (engine/assistant/style/plain_talk.py) to the stable prompt of those turns.
    # False = prompts, notes and answers as before, byte-identical
    plain_conversation: bool = False
    # answer_language_check (2026-10-25): the final answer of a conversation turn at the window written in another
    # language than the person's message (or, for a message too short to tell, the interface language) is withdrawn
    # once and asked again in theirs (engine/agents/loop/language_check.py; live: an English answer to an Italian
    # chat). False = as before
    answer_language_check: bool = False
    # coding_answer_language (2026-11-06, T10): the final report of a coding turn in another language than the
    # person's: its prose translated (code, `references` and URLs kept), never asked again (engine/agents/loop/
    # coding_language.py; measured m03: an Italian coding chat answered in English). False = as before
    coding_answer_language: bool = True
    # coding_claim_rewrite (2026-11-07, T9): a coding report claiming what the turn's record contradicts ("all tests
    # pass" after a failed run_tests) is withdrawn once and written again with the facts; still wrong = the correction
    # block as before (engine/agents/loop/claim_rewrite.py). Rules only: no claim, no token. False = as before
    coding_claim_rewrite: bool = True
    # answer_date_check (2026-10-31): a weekday in a chat answer against the calendar ("venerdì 29" on a Thursday,
    # "Domani (sabato)" on a Saturday) gets one rewrite with the exact facts, then code swaps the word; the same swap
    # on a text file or the working memory CarlEgid writes (engine/agents/loop/date_check.py). False = as before
    answer_date_check: bool = True
    # The one-rewrite gates of 2026-10-31 (engine/agents/loop/answer_gates.py, offer_assent.py): rules only, conversation
    # turns at the window. answer_parts_check: a part of a multi-part question left out (multi_part.py);
    # answer_offer_check: a "si" to CarlEgid's offer gets a note and, when the turn can tell the tool, the call;
    # answer_owner_echo_check: the user's sentence given back with the user's pronouns (owner_echo.py);
    # answer_words_check: non-words, with the machine's Italian Hunspell dictionary (non_words.py; none = nothing).
    # False = as before
    answer_parts_check: bool = True
    answer_offer_check: bool = True
    answer_owner_echo_check: bool = True
    answer_words_check: bool = True
    # rewrite_keeps_draft (2026-11-20): the note that asks a withdrawn final answer again carries that answer (at most
    # final_rewrites.DRAFT_CHARS), so "write the same answer again" has an answer to rewrite; the withdrawn answer is
    # never in the transcript. False = the note alone, as before
    rewrite_keeps_draft: bool = True
    # named_method_check (2026-11-20): in a conversation turn, a method, model, architecture or paper the answer
    # presents as real ("un approccio chiamato 'Equitable GNN'") that no source of the chat, no word of the person and
    # no page of the offline Wikipedia (history.zim_path) holds: one rewrite to search it exactly as written, then,
    # when the search found nothing, one to say it could not be verified (not that it does not exist) and point to the
    # confirmed alternatives; a question about the known problems / state of the art of a technical field answered
    # without a search: one rewrite to search first and give the established ones
    # (engine/agents/loop/named_method_check.py). On since 2026-11-21 (the owner). False = as before, byte-identical
    named_method_check: bool = True
    # answer_deeds_check (2026-11-03): the answer says CarlEgid goes, comes, accompanies or travels, as if it had a
    # place in the world, often the user's plans told back with the speakers swapped ("Sì, la accompagnerò in
    # stazione"): one rewrite (own_deeds.py)
    answer_deeds_check: bool = True
    # answer_kin_check (2026-11-03): "tua sorella <B>" when he said <B> is his partner: one rewrite (kin_names.py)
    answer_kin_check: bool = True
    # answer_personal_table_check (2026-11-04): a table to "ti piace il mare?": one rewrite (personal_table.py)
    answer_personal_table_check: bool = True
    # answer_person_swap_check: retired 2026-12-07, read by nothing (its persons-only form went; the comparison stays
    # under answer_comparison_swap_check)
    answer_person_swap_check: bool = False
    # answer_comparison_swap_check (2026-11-05, re-homed 2026-12-07): "ti sto più simpatico io o <X>?" answered "<X> è
    # più simpatica di me" (the asker's "io" taken for the answer's "me"): one rewrite (person_swap.py)
    answer_comparison_swap_check: bool = True
    # answer_stray_english_check (2026-11-05): "io resto steady e curioso": English words Italian never borrows left in
    # an Italian answer: one rewrite naming them (stray_english.py)
    answer_stray_english_check: bool = True
    # answer_music_check (2026-11-05): "mi fai ascoltare una melodia che hai composto?" with no piece played: one
    # rewrite asking to play one of CarlEgid's pieces with show_to_user (music_asked.py)
    answer_music_check: bool = True
    # harness_show (2026-11-05): a local media file of CarlEgid's or of the chat written in the answer instead of
    # shown (JSON, a call written as text, Markdown, a bare path), or its music / picture asked for and none reached
    # the user:
    # CarlEgid calls show_to_user itself at the next step (harness_show.py). False = as before
    harness_show: bool = True
    # answer_own_name_check (2026-11-05): CarlEgid's own name spoken of as someone else's, its name or the user's
    # asked and not said: one rewrite
    # (own_name.py); answer_deflection_check: a direct question asked back ("quale aspetto vorresti approfondire?")
    # instead of answered: one rewrite (deflection.py). False = as before
    answer_own_name_check: bool = True
    # answer_formal_you_check (2026-11-17): "capisco che stia lavorando" (Lei) to a user addressed with tu: one rewrite
    # (formal_you.py). False = as before
    answer_formal_you_check: bool = True
    # answer_rewrite_fidelity_check (2026-11-24): a rewrite of the person's text that changes its numbers ("diversi
    # casi" -> "due assi") or its grammatical person (impersonal -> "ho sviluppato"): one rewrite (rewrite_fidelity.py).
    # False = as before
    answer_rewrite_fidelity_check: bool = True
    # single_reply (2026-11-24): one message of the person, one final reply: a turn that is not coding and runs the
    # loop again after its reply was delivered (a fix round, a reminder) replaces that reply, kept as a hidden version
    # (engine/agents/loop/single_reply.py). False = as before (both replies under the message)
    single_reply: bool = True
    # answer_results_check (2026-11-18): football / Totocalcio results asked and no tool read them ("sono usciti ieri"
    # answered from nothing): CarlEgid starts the football agent before the answer is shown (results_asked.py).
    # False = as before
    answer_results_check: bool = True
    answer_deflection_check: bool = True
    # answer_stale_topic_check (2026-11-05): "sai costruirmi oggetti 3d in stl?" answered about the topic of the
    # message before: one rewrite naming this message (stale_topic.py). False = as before
    answer_stale_topic_check: bool = True
    # one_turn_format_note (launch report point 4, T54 S1): a fixed reply asked in an earlier message ("reply only with
    # OK") is said to have expired in the turn note (engine/agents/intent/one_turn_format.py). False = as before
    one_turn_format_note: bool = False
    # written_for (SG-10, 2026-12-18): a piece for other people (an email, a post, slides, a report, a PR description)
    # is fitted to its audience and the answer opens with one correctable line outside it, "Scritto per: ..."
    # (engine/agents/intent/written_for/, engine/agents/loop/written_for_line.py). False = as before
    written_for: bool = True
    # answer_errand_check: retired, read by nothing (its check went with the person features); kept so older
    # settings files still load
    answer_errand_check: bool = True
    # answer_friend_talk_check: retired, read by nothing (its check went with the person features); kept so older
    # settings files still load
    answer_friend_talk_check: bool = True
    # answer_art_kind_check (2026-11-06): asked for drawings (the gallery has none) the answer called a portrait "un
    # ritratto mio che ho disegnato": one rewrite (art_kind.py). False = as before
    answer_art_kind_check: bool = True
    # answer_sense_check: retired, read by nothing (its check went with the person features); kept so older
    # settings files still load
    answer_sense_check: bool = True
    # enable_named_tools (2026-10-25): a tool the model calls by name that exists but was not offered in the turn is
    # enabled as find_tools would (same availability policy and context budget), then validated and permitted as any
    # call (engine/agents/loop/argument_check.py enabled_by_name). False = the "not available" error as before
    enable_named_tools: bool = False
    # work_question_first (2026-10-25, P2-10 turns30): in a coding chat a short question about the work done
    # ("riassumi cosa hai cambiato", "which file did you change?") skips the pre-act phases and gets one note: answer
    # from what was done, do not resume the task unasked (engine/coding/turn/work_question.py). False = as before
    work_question_first: bool = False
    # project_requests (2026-11-19, FACE_TAG): a short request in a coding chat gets the person's earlier requests on
    # the same code folder (every chat, the last 30 days) as one step note, the later one winning a conflict
    # (engine/coding/turn/project_requests.py). False = as before
    project_requests: bool = True
    # project_memory (2026-11-20, FACE_TAG): CarlEgid keeps the project's own folder .carlegid/ (README, MEMORY.md
    # index, memory/<name>.md one fact each) in the user's own projects, creates it on the first coding turn, gives
    # each coding turn its index and the requirements in full, and the model writes it with the project_memory tool
    # (engine/coding/turn/project_memory.py). False = nothing is created nor read
    project_memory: bool = True          # back on 2026-11-20: past turn notes no longer compact mid-turn
    # side_step_learning (2026-10-25, P2-10 3b): the localization symbol pick and the spec inference, each a side
    # question before the first step, are skipped on a model / machine where they were useless FAILS_TO_SKIP times in
    # a row, retried once every RETRY_EVERY skips (engine/agents/strategy/side_steps.py). False = as before
    side_step_learning: bool = False
    # addressee_fix (2026-10-25): "Buona giornata a te, e a Alex" said to Alex: "e a <their own name>"
    # after a wish addressed to the person is removed (engine/assistant/style/self_addressee.py). False = as before
    addressee_fix: bool = False
    # present_world_check (2026-10-29, TODO.md item 40): off | caveat | log. A model labels each sentence of the final
    # answer of a conversation turn (never coding, plan or a delegated run) claim / supported / habitual with the
    # turn's evidence. caveat (owner 2026-10-29; true / on mean it) = before saving, each claim about now with nothing
    # behind it gets "(not verified: from my training data, it may have changed)" in the person's language: no other
    # call, no regeneration, no sentence removed. log = the measure only: off its path, counts logged and traced, the
    # answer unchanged (engine/agents/review/present_world.py). present_world_check_model: "" = the turn's own model.
    # off = as before
    present_world_check: str = "off"
    present_world_check_model: str = ""
    # live_page_reading: a chat turn asking for a live fact (timetable, fare, price, opening hours) that searched gets
    # the best result pages opened by CarlEgid itself, through fetch_webpage's guards (engine/agents/loop/live_pages.py)
    live_page_reading: bool = True
    # chat_search_limit: web searches of a chat turn; a query missing a place of the route is corrected, a near-identical
    # one answered from the turn's cache, one beyond the limit refused (engine/agents/loop/search_guard.py). 0 = off
    chat_search_limit: int = 3
    # chat_turn_seconds: wall-clock budget of a chat turn, delegated work included; past it the turn closes at the next
    # step boundary with an answer from what it has, no tools (engine/agents/loop/chat_budget.py). 0 = off
    chat_turn_seconds: int = 300
    # A slow model's extra time is not the turn's work (owner 2026-12-17): each model call counts at most its tokens at
    # these reference speeds, a normal local model on a GPU (a 7-9B model at Q4 on a consumer GPU reads 1000-3000
    # prompt tokens/s and writes 30-60 tokens/s: the low end, so a normal model's call counts as it is), the rest is
    # left out like a model load (engine/llm/residency/model_waits.py). 0 = off (all model time counted)
    chat_turn_reference_prefill_tps: float = 1000
    chat_turn_reference_decode_tps: float = 30
    # chat_turn_max_seconds: the absolute wall-clock cap of a budgeted chat turn, nothing left out (model loads, GPU
    # waits, slow-model time) can take it past this; the user's time on a permission dialog is still not counted.
    # Never below the turn's own budget. 0 = no cap
    chat_turn_max_seconds: int = 1200
    # A chat turn that can be retried (engine/agents/loop/model_stall.py): after agent.first_token_warning_s, from
    # first_token_stall_s a model on the CPU with the GPU memory free is aborted and retried once (0 = off)
    first_token_stall_s: float = 120
    first_token_limit_s: float = 600    # no first token by this many seconds: the same, any placement (0 = off)
    # The time a chat turn's first request may be planned to read its prompt, from the model's measured prefill speed
    # (engine/agents/loop/prefill_budget.py): over it the history is compacted, else the fast model answers (0 = off)
    first_token_budget_s: float = 600
    model_failure_retry: bool = True    # one automatic retry of a chat turn's timed out / disconnected model call
    # verified_results: results read as a careful assistant does: the same failing call refused in a chat turn, the
    # files a tool says it made read back, the effects it declares probed (receipts, SG-2: loop/receipt_check.py), a
    # failed tool named in the answer, the web values found in what was read (result_checks, value_check.py)
    verified_results: bool = True
    # verified_results_retry_exec: with verified_results, an execution tool (run_shell, run_python, python_session)
    # whose same call failed may run ONE identical re-run before the refusal: a flaky test may pass the second time
    # (Q9). Read-only tools keep the refusal. false = as before (off until real chats show the false refusals)
    verified_results_retry_exec: bool = False
    # deliverable_checks (EV-1, engine/agents/review/deliverable_check.py): a turn that is not coding and made a result
    # (document, table, AppliCE, sound, video, 3D model, picture) has the properties its request asked (a total
    # recomputed from the input table, the parts, a length, a size, a format) checked with the installed readers, no
    # model call: passed / failed / unverified / inapplicable in the delivery report, a partial result never shown
    # complete. Off until the lab's A/B (TODO EV-AB)
    deliverable_checks: bool = False
    # EV-3 (EV26-03): one evidence label per answer in its footer, from the checks that already ran in the turn (document
    # check, verification card, receipts): verified by a check / supported by sources / partly supported / not checked /
    # not answerable from the sources; no model call, no probability; a turn with no check gets none
    # (engine/agents/review/evidence_label.py). False = no label
    evidence_labels: bool = False
