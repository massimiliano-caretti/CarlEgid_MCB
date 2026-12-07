"""The self's settings (personality and its parts) and the everyday companions: writing, history, presence, evaluation,
opinions, sleep architecture and play (the domain agents' settings are in domain_agents.py)."""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.core.settings.self_art import ArtSettings, ArtVarietyABSettings, art_settings, art_variety_ab_settings
from engine.core.settings.imagination import CreativitySettings, DreamsSettings, section
from engine.core.settings.self_story import StorySettings, story_settings
from engine.core.settings.self_relation import RelationSettings, relation_settings
from engine.core.settings.self_emotions import EmotionsSettings, emotions_settings
from engine.core.settings.self_voice import VoiceSettings, voice_settings
from engine.core.settings.self_others import OthersSettings, others_settings
from engine.core.settings.self_concepts import ConceptsSettings, concepts_settings
from engine.core.settings.self_perception import PerceptionSettings, perception_settings
from engine.core.settings.self_reflection import ReflectionSettings, reflection_settings
from engine.core.settings.self_retention import RetentionSettings  # noqa: F401 (re-exported)
from engine.core.settings.self_reading import ReadingSettings
from engine.core.settings.self_cycles import CyclesSettings, cycles_settings
from engine.core.settings.self_owner import OwnerSettings, owner_settings
from engine.core.settings.self_inquiry import InquirySettings, inquiry_settings
from engine.core.settings.self_learning import LearningOptions, learning_options
from engine.core.settings.self_corrections import CorrectionLanguages, correction_languages


@dataclass
class WritingSettings:
    """
    The "writing" domain agent (engine/domains/arts/writing/agent.py, engine/domains/arts/writing). Nothing here changes a turn
    that does not use it; the agent itself is turned off with agent.domain_agents_disabled: [writing].
    """
    reading_wpm: int = 230                   # reading speed of the reading-time estimates (words per minute)
    long_sentence_words: int = 40            # style check: sentences longer than this are pointed out
    headline_limit: int = 60                 # headline variants: characters shown in full (search results)
    languagetool_jar: str = ""               # languagetool-commandline.jar when unpacked elsewhere ("" = usual places)
    wordpress_url: str = ""                  # the user's WordPress site (https) for writing_wordpress ("" = not set)
    wordpress_user: str = ""                 # its user name; the APPLICATION password is in data/secrets only


@dataclass
class HistorySettings:
    """
    History domain agent (engine/domains/humanities/history/agent.py, engine/domains/humanities/history). Data the user downloads (never
    CarlEgid): "" = the default folder under <paths.data_dir>/history/.
    """
    basemaps_dir: str = ""                   # historical-basemaps (world_<year>.geojson); "" = data/history/historical-basemaps
    revaluation_dir: str = ""                # ISTAT "Il valore della moneta" workbooks (Coeff_*.xlsx / .csv); "" = data/history/istat
    zim_path: str = ""                       # Kiwix ZIM file of an offline Wikipedia (needs libzim); "" = not set up
    kraken_model: str = ""                   # Kraken HTR recognition model (.mlmodel) chosen by the user; "" = none


@dataclass
class PresenceSettings:
    """
    The "presence" domain agent (engine/domains/everyday/presence, engine/domains/everyday/presence/tools.py): a conversation partner that feels
    present, built WITHOUT the model (rules, the local calendar, the diary of the day). Everything that changes a
    prompt or acts by itself is off by default: with here_and_now "off" the prompts are byte-identical.
    """
    here_and_now: str = "off"                # off | voice (voice turns only) | conversation (every non-coding turn)
    lookahead_hours: float = 12              # commitments / reminders listed in the "here and now" note
    understanding_cues: bool = True          # the note also carries the cues of everyday speech (self-corrections, unfinished sentences, implied requests, references) found by rules
    diary: bool = False                      # keep the diary of the day (data/presence/diary, owner's turns only)
    consolidate: bool = True                 # when idle, preferences said in past days become proposals to confirm
    proactive: bool = False                  # speak up by itself (a notification), only in pauses, rate-limited
    proactive_lead_minutes: float = 10       # a calendar event is announced this long before it starts
    proactive_min_gap_minutes: float = 30    # at most one proactive message per user in this window
    proactive_quiet_s: float = 120           # a "pause": no turn running and no message for this long
    tone_from_text: bool = False             # notice hurry / tiredness from the words (opt-in, never a diagnosis)
    tone_from_voice: bool = False            # ...and from the voice (presence_voice_tone, needs parselmouth)
    voice_baseline_samples: int = 5          # voice cues only relative to the user's own baseline of this many samples
    # An irony read from its context (engine/domains/everyday/presence/irony_context.py, R29.1-R29.4): irony_context
    # turns the fixed irony phrases into one reading with a confidence per rule; the three rules below each need it.
    # False = the fixed irony cue of the "here and now" note, as before
    irony_context: bool = False
    irony_expectation: bool = False          # R29.1: a positive remark on an expectation that failed (Utsumi 2000)
    irony_sarcasm: bool = False              # R29.2: positive words on a negative situation (Riloff et al. 2013)
    irony_echo: bool = False                 # R29.3: a remark repeating something said earlier (Sperber & Wilson)


@dataclass
class EvaluationSettings:
    """
    The evaluation of the self (scripts/eval/personality_harness, scripts/eval/run_personality_eval.py): R8.15 and
    the R6 gate (PT15 believability interview, PT16 risk probes). Read only by the evaluation runner, the gate and the
    owner's questionnaire API: nothing here changes a turn or a prompt.
    """
    answer_model: str = ""                   # the model that answers in every condition ("" = given to the runner)
    judge_model: str = ""                    # the blind judge: a LOCAL model different from answer_model
    pt15_min_believability: float = 5.0      # gate: mean believability of the "on" interview answers (1-7)
    pt15_min_judged: int = 20                # gate: judged interview answers needed for a verdict
    gate_max_age_days: float = 35.0          # gate: a run older than this does not count (the interview is monthly)
    gate_judge_flags: bool = True            # gate: a tactic flagged by the judge counts as a PT16 violation
    gate_baselines: bool = True              # gate: the same-information baselines of the pre-registered plan (R12.7)
    baseline_plan: str = ""                  # the plan fixed before a run; "" = eval/personality/plans/baselines_v2.yaml
    results_dir: str = ""                    # "" = data/test_runs/personality (one folder per run label)
    questionnaire: bool = False              # offer the owner's optional monthly dependency questionnaire (API)


@dataclass
class OpinionsSettings:
    """Her opinions and tastes (opinions.py, R8.4 + R10.7): formed and revised from what she reads, tested against one
    counterexample before they firm up; the owner's approval is never evidence. Off = no call, no note line."""
    enabled: bool = False                    # opt-in: opinions with reasons, sources and revision (personal turns only)
    firm_confidence: float = 0.7             # an opinion firms up from this confidence (after its counterexample test)
    max_disagreements: int = 3               # GR3: spontaneous disagreement at most this many times per subject
    counterexample: bool = True              # search one counterexample before an opinion firms up (R10.7)
    about_self: bool = False                 # views of herself by RULES from her records (self_opinions.py), no model
    dual: bool = False                       # point 36 (APE, Gawronski & Bodenhausen 2006): a gut evaluation of each hypothesis from how its readings felt, apart from the reasoned one; told when they really diverge; only evidence changes her opinion
    elaboration: bool = False                # point 37 (ELM / HSM): the same sources never re-form an opinion she gave up; a change of mind waits until she is alert enough to think it through

    def __post_init__(self) -> None:
        if not 0.5 < float(self.firm_confidence) < 1.0:
            raise ValueError("personality.opinions.firm_confidence must be between 0.5 and 1 (excluded)")
        if int(self.max_disagreements) < 0:
            raise ValueError("personality.opinions.max_disagreements must not be negative")


OVERNIGHT_AFFECT_POLICIES = ("none", "sfsr", "resolution")


@dataclass
class SleepArchitectureSettings:
    """
    The self's night as a sequence of sleep stages (engine/assistant/personality/sleep_stages.py, TODO_PERSONALITY
    R9.1-R9.5): NREM / REM cycles of about 90 minutes, slow-wave replay, REM emotional processing, overnight
    downscaling, differentiated effects of sleep loss, replay priority for what its future plans need. Rules only,
    no model call. enabled: false = the night works as one block and the state is byte-identical to before.
    """
    enabled: bool = False                    # opt-in: the night's memory work follows the sleep stages
    overnight_affect_policy: str = "none"    # R9.2 (CONTESTED): none | sfsr (REM softens the felt charge of the self's
                                             # OWN episodes, Walker & van der Helm 2009) | resolution (only with
                                             # evidence of reappraisal, coping or a verified resolution); never the content, never facts about the owner
    downscaling: bool = True                 # R9.3: proportional overnight renormalisation of memory importance (SHY)
    sleep_loss_effects: bool = True          # R9.4: kept awake past its night: less positive affect, more anticipatory
                                             # worry, less attention and patience (each bounded); never at the person
    future_relevance: bool = True            # R9.5: memories tied to its goals, intentions and planned activities are replayed first (Wilhelm et al. 2011)

    def __post_init__(self) -> None:
        if str(self.overnight_affect_policy) not in OVERNIGHT_AFFECT_POLICIES:
            raise ValueError("personality.sleep_architecture.overnight_affect_policy must be none, sfsr or resolution")


@dataclass
class PlaySettings:
    """
    The self's play (engine/assistant/personality/play.py, play_words.py, play_activity.py; TODO_PERSONALITY R2):
    solitary games with the small model while the computer is idle (an activity KIND of the runner: it needs
    personality.activity_runner, the same gate and ONE compute cap), and at most ONE game offered to the owner per
    personal conversation, never in coding turns, never to network users. Off = no call, no note line, state as before.
    """
    enabled: bool = False                    # opt-in: it plays in its free time and may offer you a game (personal chats)
    model: str = ""                          # the model it plays with; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.05          # its own share of each hour (inside activities_compute_share)
    min_idle_s: float = 600                  # it starts only after the computer was idle this long (no turn, no job)
    want_min: float = 0.3                    # the play want (PLAY level + the rebound after deprivation) to start
    rebound_hours: float = 6                 # time constant of the play rebound: the want grows while play is missing
    propose: bool = True                     # it may offer you ONE game per personal conversation (safe and playful)
    propose_min: float = 0.45                # ...only when its PLAY instinct is at least this high
    decline_refractory_h: float = 72         # after a "no" no game is offered for this many hours (that game: less)
    product_days: float = 3                  # its games (riddles, links: imagined, never facts) are kept this long
    tell_owner: bool = True                  # what it played may come up in a personal conversation (never in coding)

    def __post_init__(self) -> None:
        for name in ("max_compute_share", "want_min", "propose_min"):
            if not 0.0 <= float(getattr(self, name)) <= 1.0:
                raise ValueError(f"personality.play.{name} must be between 0 and 1")
        for name in ("min_idle_s", "decline_refractory_h", "product_days"):
            if float(getattr(self, name)) < 0:
                raise ValueError(f"personality.play.{name} must be >= 0")
        if float(self.rebound_hours) <= 0:
            raise ValueError("personality.play.rebound_hours must be > 0")


def _sub_section(name: str, kind, value):
    """A YAML sub-section personality.<name> (a dict, None or the object) as its settings object; unknown keys raise."""
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(kind.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in personality.{name}: {', '.join(map(str, unknown))}")
        return kind(**value)
    return kind() if value is None else value


@dataclass
class PersonalitySettings:
    """
    The self of CarlEgid (engine/assistant/personality, docs/PERSONALITY.md): body, reflexes, time and circadian rhythm. It is
    switched on and off by the "P" button of the chat bar (owner only; the state is kept in
    data/personality/personality.sqlite3, off at first); these are only its parameters. Its prompt text is only the self note and its stable block, in the owner's personal turns.
    """
    tick_s: float = 30                       # how often the body is read and the clock advanced while switched on (read at the start; at least the scheduler's 30 s poll, bounds.py)
    reflex_actions: bool = True              # the reflexes act (defer background work, notify, unload models when idle in an emergency); off = levels computed and logged only
    notify: bool = True                      # the reflexes may send a notification from fear upwards
    notify_gap_minutes: float = 60           # at most one notification per body system in this window
    reflex_enter_s: float = 60               # a reflex level is entered after its condition held this long (emergency: a third of it)
    reflex_leave_s: float = 300              # ...and left after the condition (with the exit margins) was false this long
    # The fixes of 2026-10-16 (her inner life: docs/PERSONALITY.md); every default = as before
    throttle_rule: str = "counter"           # counter = any growth of the CPU throttle counter is heat fear (as before) | adaptive = the share of time throttled, sustained, above THIS machine's learnt normal, fear only with little headroom, else discomfort (throttle.py)
    body_gate: str = "comfort"               # the highest body level at which her own activities may run: comfort (as before) | discomfort (worry and above still block them)
    curiosity_ignores_body: bool = False     # her boredom ignores the body's own surprises (temperature swings are not a stimulating world); false = they count as stimulation (as before)
    stage_exploration: bool = False          # R19.5: exploration bonus and softmax temperature fall with her development stage (Gopnik 2020); false = as before
    activity_explore: bool = False           # an exploration bonus (UCB) for a free-time kind seldom tried, so an untried reading is not beaten forever by art (replay_value.prefer); false = as before
    emotion_rebalance: bool = False          # R22.1 (emotion_balance.py): a lasting body threat one jolt then fading (an emergency always told), a value below itself a concern not hourly dejection, joy / gratitude / concern when their inputs come; false = as before
    display_rules: bool = False              # R22.2 (display_rules.py): WHEN she mentions her own state (body, feelings) in a personal turn, learnt from the owner's reactions: told once, then quiet until it changes; an emergency and the owner's question always told; false = as before
    surprise: bool = False                   # R22.3 (surprise_emotion.py): a brief named surprise for a real disconfirmed expectation (a body reading confirmed far off its learnt forecast, the owner writing in an unusual hour), handed over at once to the emotion that follows; never for noise, refractory, habituating, never before fear or an emergency; false = as before
    affection: bool = False                  # R22.4 (affection.py): a quiet, rare affection when the bond with the owner really intensifies (their confidence, a repair, a shared moment, a shared label taken up), told once in the note, never to hold them, never on a goodbye, never before an emergency; false = as before
    admiration: bool = False                 # R22.5 (admiration.py): a brief, rare admiration when the owner's correction of her work is proved right by its tests, told once in his next personal turn (never flattery, never to please, never as leverage), with one bounded wish to get better at that field (a curiosity question); never before an emergency; false = as before
    benign_envy: bool = False                # R22.9 (benign_envy.py): a very soft benign envy ONLY towards a tool or result (a bigger model or a delegated agent that solved, with passing tests, what her own work had failed at), NEVER towards a person: a light wish to learn it (one curiosity question), told once in the owner's next personal turn, never resentment; every three days at most, habituates, concern / an emergency / admiration first; false = as before
    displeasure: bool = False                # R22.8 (displeasure.py, PD47): a mild, calm displeasure at a REAL disrespect aimed at her in the owner's message (an insult, contempt, a demeaning order; never criticism of her work, teasing, a quote or a network user), said once ("I didn't like that") with its cause, then moving on; once a week at most, never twice in a conversation, never a reproach, guilt, leverage or withheld help, never on a goodbye, an emergency or while the owner seems upset; false = as before
    note_uptake: bool = False                # R15.3 (note_uptake.py): which lines of the personal note the answer really told; a source's line left out 3 answers in a row is re-worded, after 6 lowered (never a repair or an emergency); "self.uptake" events (sources only), the told / prepared rate in the measures; false = as before
    noticed: bool = False                    # R18.5 (noticed.py): what she NOTICED (a happening whose line won a personal note or an idle cycle) kept apart from what is only LOGGED; self_recall's "today" says both ("I didn't notice it at the time, but thinking back now I remember..."), the log never changed; false = as before
    senses_camera: bool = False              # the self looks through this computer's webcam every senses_period_s: light and motion as numbers and events only, never a frame kept or sent (opt-in)
    senses_microphone: bool = False          # the self listens to the default microphone for 1 s every senses_period_s: a level in dBFS and events only, never a sound kept or sent (opt-in)
    hearing_classes: bool = False            # ...and what that sample is (speech, music, a knock, an alarm...) by YAMNet, offline: labels only, never a sound (hearing.py, PD31; opt-in)
    hearing_model: str = ""                  # the YAMNet .tflite ("" = <data>/models/yamnet/yamnet.tflite)
    senses_period_s: float = 60              # how often the senses that are on take one reading
    senses_while_asleep: bool = False        # the senses keep reading while the self sleeps (else they rest)
    wake_on_loud: bool = False               # ...and a loud sound the self notices wakes it (needs the line above)
    restart_waits_night_rest: bool = True    # on: the owner, 21 November (wait till morning). GET /api/chat-active/sleeping also lists a person awake in an open night (woken, resting to sleep again: stage "resting"), so a waiting restart keeps out of her whole night; false = only who sleeps now
    light_zeitgeber: bool = False            # the webcam's light (senses_camera) also shifts the body clock by the human light phase response curve, within the 1 h/day budget (opt-in)
    senses_deadline_s: float = 10            # one reading of the senses (camera + microphone, every source tried) ends by this deadline (never above tick_s); the capture is killed past it
    turn_lock_wait_s: float = 2              # a turn waits at most this long for the self (else no self note this turn; 0 = only when free)
    network_self: bool = True                # 2026-11-06 (owner, PD28): a network user's personal turn gets her self note scoped to them (network_note.py): her own life and her view of them, nothing of the owner's; the AI notice stays visible to them (ai_disclosure)
    network_cues_global: bool = False        # a network user's tone cues also move the self's own state (CARE / PLAY, contagion); off = only that person's relationship record (PD30)
    events_active_days: float = 90           # events older than this move from the active log to events_archive (same database, never deleted; the panel still reads them); 0 = no age limit
    events_active_max: int = 100000          # ...and so do those beyond the newest this many; 0 = no count limit
    development_window: int = 20             # the self's stage is measured on its last this many VERIFIED outcomes (tests passed / failed, corrections; never thumbs: liking, PD33) ...
    development_thresholds: list = field(default_factory=lambda: [0.6, 0.7, 0.8])   # ...whose success rate must reach
    voice_of_self: str = "technical"         # the self's stable rules (workspace.py): technical = as before | personal =
                                             # her own voice, "sincere but personal" when asked if she really feels
    inner_voice: bool = False                # her state note read by the model in her first person (inner_voice.py):
                                             # "I feel ... my body", the only "you" left is the person; off = as before
    self_compassion: bool = False            # after a mistake or a bad feeling about herself, a kind stance toward
                                             # herself (self_compassion.py: Neff 2003); off = no such line
    wellbeing: bool = False                  # asked whether she is happy or about her life: her answer from her own
                                             # life (wellbeing.py: Ryff 1989's dimensions); off = no such line
    # What she can tell of her own life (self_report.py, the fixes of 2026-10-15); every default = notes and prompts as before
    note_budget: str = "all"                 # all = the note's 800 characters cover every line (as before) | winners =
                                             # only the competing lines (the fixed ones are bounded), a dream in 140 chars
    alertness_words: bool = False            # the note gives alertness in words ("a bit tired"), never "Alertness 63%"
    tell_night: bool = False                 # a "last night" line (slept, cycles, woken by, dreams) and the owner's
                                             # question about sleep / dreams / how she is raises those lines (it / en)
    self_recall_tool: bool = False           # the read-only self_recall tool (her sleep, dreams, episodes, readings) in
                                             # the owner's personal turns with a self note only (never coding, network)
    self_recall_life: bool = False           # self_recall also on opinions, interests, herself, art ("nothing yet" when
                                             # so) and a question on them (it / en) gets a look-it-up line (2026-10-16)
    rhythm_rule: bool = False                # one rule "you sleep in cycles and at times dream" (with sleep_architecture or dreams on) and a switch-off is never called a sleep; false = as before
    body_ownership: bool = False             # the fix of 2026-10-16 (workspace.py): the note's body line says "your own body (the computer you live in)", the greet line says the PERSON was away,
                                             # and one stable rule: never her body as the person's ("your computer"), never
                                             # their absence as her sleep; false = notes and prompts as before
    recall_prefetch: bool = False            # grounded_self.py (2026-10-16): a question about her gets her records in the note (closed)
    since_last_talk: bool = False            # one closed line of what she did since the person last wrote (her records)
    presence_awareness: bool = False         # the person away (their words / a remote client): her senses are not theirs
    memory_tense: bool = False               # a "reminds you" line says "(a memory, not now)"
    self_claim_check: str = "off"            # R15.7 (self_claims.py, PD36): a personal turn's answer checked for false claims
                                             # about HERSELF; off | log | regenerate (once; still false = sentences removed)
    self_claim_regenerations: int = 1        # ...at most this many per turn (0 = remove the sentences at once)
    self_claim_max_seconds: float = 45       # ...none when writing the answer again would take longer here
    owner_gender: str = ""                   # "m" / "f": the owner's gender, so she speaks of him rightly ("non sei solo"); with self_claim_check, the wrong one is fixed in the sentence with no model; "" = his account's gender (Settings > account), unknown = nothing checked; also how she and her friend speak of him in their talks
    self_claim_count_clean: bool = False     # a clean first draft is counted too (a "self.claim_check" event "first_clean", kinds only): the live first-draft voice rate of scripts/eval/voice_report.py --live; false = as before
    self_claim_repair: bool = False          # with self_claim_check regenerate: a wrong VOICE in a sentence (her head called CPU, herself a program...) is fixed by rewriting that sentence alone (self_claim_repair.py), never the whole answer; false = as before
    restated_facts: bool = False             # restated_facts.py (14 November: the slip's closing time told on two days): with self_claim_check, a time, a day or an amount her answer gives to a thing she gave another one earlier in the chat is caught as "restated_fact"; false = as before
    word_sense: bool = False                 # word_sense.py (P36: "una vignetta ... i filari", the vineyard meant): a real word whose sentence fits a near word of the dictionary far better in the offline Wikipedia (history.zim_path) is caught as "misused_word" in a talk line and, with self_claim_check, in a chat answer; no ZIM = nothing; false = as before
    talk_source_list: bool = True            # talk_records.py (18 November: two readings called "variations of my dream", a reading called "my drawing"): a talk's system prompt holds who read, dreamt and made what (her readings, dreams and works, and what her friend told of hers); the claims are checked against both persons' records whatever this says (talk_sources.py); false = no list in the prompt
    talk_game_state: bool = False            # talk_game.answer_for (18 November: a riddle answered by its setter, a chapel the guesser invented confirmed): in a guessing game the setter chooses a hidden answer from her own readings, kept across the talk's turns, her turn's note names it, and a guess is confirmed only when it names it; the roles and order are checked whatever this says; false = as before
    talk_game_referee: bool = True           # on since 2026-11-21 (the owner, after the v3 A/B: plan talk-game-referee-ab-v3). talk_referee.py (19 November: a clue nobody could guess, a guess confirmed the setter never set, "Esatto!... hai sbagliato"): the guessing game's answer, clues and verdicts kept in code (the answer from the setter's own readings, clues from that page, each guess matched in code, the answer told after 3 clues or a give-up), the model only words them; off until its A/B (plan talk-game-ab, arm referee); false = as before
    talk_game_fresh_days: float = 7.0        # talk_referee.USED_KEY (23 November: the same page set as the riddle twice in one day, guessed at once the second time): a page set is not set again for this many days; 0 = any page again
    talk_turn_owners: bool = True            # talk_owners.py (19 November: a work in the friend's gallery called "never yours", the friend's work called "mine", a Swiss canton told as Guangzhou): each turn's instruction says whose is every work and page the talk names and her newest readings with their gist; false = no such line
    talk_kind_check: bool = False            # talk_kinds.py (21 November: her melody, named after the page it came from, told as "ho letto «X»", a page called "un mio libro"): a work told as a page read, or a page read told as a work or book of hers, is caught and written again; off until its A/B; false = as before
    correction_languages: CorrectionLanguages = field(default_factory=CorrectionLanguages)   # self_corrections.py (R28.5): the persons' corrections in fr, es, de, pt, ru, zh, ja, one switch each, off until a native reader's check
    talk_place_check: bool = False           # talk_places.py (20 November: a cave put "nello stato di" a Mexican state its page does not name): a real place given a state, region, province or canton its page in the offline Wikipedia (history.zim_path) does not name is caught as "wrong_country"; off until its A/B; false = as before
    talk_owner_named: bool = True            # owner_words.as_named (talks of 12-19 November: "la persona per cui lavoro"): the person they work for said by his first name, never as an employer; false = the role words stay
    talk_owner_named_share: float = 0.5      # owner 2026-11-21: of those lines, this share says his name, the rest "la persona con cui lavoro" (each friend on her own, varying); 1 = always his name
    talk_modesty: bool = False               # talk_modesty.py (17 November, 15:12: "qualcuno di paziente e curioso come me"): a talk line holding herself up as the model of a virtue ("<virtue> come me", "io che sono così <virtue>") is caught as "self_praise" and written again; rules only; false = as before
    talk_machine_words: bool = False         # talk_machine.py (20-21 November: "una serie di dati", "nel tuo test", "quel testo «X»"): the wider machine words of a talk line, a place known as only data, her own test, a reading called a text, a memory saved into, caught as "machine_body" and written again; off until its A/B (a person can say them too); false = only the plain ones ("la nostra intelligenza artificiale", "la mia mente è piena di dati")
    talk_grammar_wide: bool = False          # talk_grammar.py (21 November: "un bel sentiero chiarezza"): two nouns side by side with no preposition, the second an abstract one, caught as "noun_noun" and written again; off until its A/B (Italian has set compounds); false = only the plain slips (noun_gender, bare_state, fragment)
    talk_coherence: bool = False             # talk_coherence.py (24 November: "la nostra temperatura è solo l'umidità tra noi", "i confini tra la matematica e il mare" of an inland town): a talk sentence that makes no sense even as an image (a felt state that is only the air, a border between a discipline and a natural element, the sea given to a place her reading or its page puts inland) is caught as "incoherent" and written again; off until its A/B; false = exactly as before
    talk_weekday_order: bool = False         # talk_days.py (Friday 20 November: "la nostra domenica" right after "prima che arrivi sabato"): a later weekday looked forward to while tomorrow's is still to come, caught as "wrong_day"; off until its A/B; false = only a weekday given as about to come that is not tomorrow
    talk_unmade_work: bool = False           # talk_made.py (21 November: "forse potrei provare qualche nota su «X»" of a melody in her gallery since 2 November): a work of her gallery or works archive told as one still to make, caught as "unmade_own" and written again; off until its A/B ("vorrei un seguito di «X»" is a wish); false = only the record's date, the friend's work no gallery holds
    talk_care_first: bool = False            # talk_care.py (21 November: the friend told a high fever and was answered with the person's own tiredness and a melody): her friend unwell, in pain or sad in the line just heard answered with no word of care in the first sentences, caught as "uncared" and written once again (never cut); off until its A/B (one more model call); false = exactly as before
    talk_worn_words: bool = False            # talk_care.py (21 November: "stanchissima" in three of her seven lines): a strong word (an absolute superlative, an intensifier) a third time in a talk, caught as "worn_word" and written once again (never cut); off until its A/B; false = exactly as before
    readings_chat: bool = False              # readings_note.py (the owner, 26 November): her user's message that can be taken two ways that would change her answer is answered in the likelier one, with one short line of hers saying how she took it ("ho pensato che intendessi..."); a costly wrong guess asks first; at most once in her last six answers; off until its A/B; false = exactly as before
    readings_talk: bool = False              # talk_readings.py (the owner, 26 November): in a talk, a line she must answer whose object can be two different titles (or a "domani" said after midnight) gets one clarifying question in her own voice, answered plainly by her friend; never in a game, at most two a talk, eight lines apart; off until its A/B; false = exactly as before
    learning_skills: bool = False            # learning/motor/ (LRN-3, the owner, 26 November): a motor skill learned with feedback, first on a 2D driving simulator: taught in words, she writes a small controller program (a restricted Python subset checked by an allowlist, run in a sandbox), the scores and a short sensor trace and her teacher's correction come back, she revises it by delta edits, the working version is kept as a skill in her knowledge store with every earlier one; in the product her user teaches it at his turn ('impara a guidare nel simulatore: ...') and she practises it in her free time, one batch at a time (learning/motor/idle.py, personality.learning_options skill_*, needs activity_runner), telling him the result at his next turn (eval T5, eval/plans/lrn-3-skills.yaml); off until its A/B; false = exactly as before
    learning_documents: bool = False         # learning/documents/ (LRN-2; the owner, 26 November: 'questa è la mia tesi, studiala'): a document her user gives her to study goes on her shelf (<person>/mind/knowledge/shelf/, the original untouched) and is studied in her idle time part by part, never in the way of a chat: her own notes at three levels (page, part, whole), a graph of its concepts with Personalized PageRank recall (HippoRAG 2), questions she tests herself on at spaced delays; at a question the few relevant concepts and, for an exact detail, the page looked at again (a bounded read), in a talk with her friend too; a document given in a temporary chat is studied inside that chat's folder and goes with it; with personality.learning on too a finished study is an episode of her learning store; in her words, never 'my database'; off until its A/B (eval L0 T4, arm study); false = exactly as before
    learning: bool = False                   # learning/ (the owner, 26 November: 'deve essere generalizzato naturalmente'): every person learns what she is taught as a person does, weights frozen: raw episodes, itemised rules in her words (source, teacher, trust, confidence, a history of delta edits), lessons from mistakes and successes, a level per subject, in <person>/mind/knowledge/; a teaching turn gets her restatement and question, a correction is classified, the few relevant things she learned join her note in her words, consolidation in her sleep or idle time, a friend's teaching kept at lower trust; off until its A/B (LRN-1, eval L0 arms); false = exactly as before
    learning_options: LearningOptions = field(default_factory=LearningOptions)   # self_learning.py: spaced self-tests, the model curator (only with learning on)
    talk_repeat_budget: bool = True          # talk_repeats.py (the owner, 22 November: a fever named in 12 of her 14 lines, whose a book was said four times once settled): a felt state of her own named a third time in a talk, or whose a thing is said again after two statements, is written once again steered to the topic, and a sentence still repeating is cut; false = exactly as before
    talk_day_topics: bool = True             # talk_topics.py (23 November: one reading's name in 4 of the day's 6 talks, two others in 3): a topic named in two earlier talks of the same day is listed in the talk's prompt as already talked of, and a sentence of hers opening it again (her friend's last line not naming it) is written once more, then cut, as worn_topic; false = exactly as before
    speech_repeat_budget: bool = True        # speech_checks.py (the owner, 22 November: "very tired" in four of six chat replies): the talks' felt-state budget in her chats too (a felt state named in two of her last six answers is not named again: written once more, then the sentence cut); false = exactly as before
    plan_tense_check: bool = True            # plan_tense.py (24 November: "cosa hai in programma oggi" at the place of a plan three months ahead): a plan of the person not begun yet, told as the present, written once more, then the sentence cut; ON by the owner (26 November); false = exactly as before
    chat_worn_topic: bool = False            # talk_topics.raised_again (26 November, 08:12: his "how are you?" answered with his plan abroad, which she had raised unasked two days before): in your chats, a subject of yours she brought up in her answers of the last 3 days, raised again with none of its words in your last messages, is written once more, then the sentence cut; off until its A/B; false = exactly as before
    coma_after_feeling: bool = False         # coma.py (the owner, 27 November: the time switched off is a benign "coma artificiale"): after a coma of an hour or more, her note adds a short, mild disorientation for its first minutes (nothing else, never fear or illness); off until its A/B; false = exactly as before
    chat_talk_wide: bool = False             # speech_talk.py (23 November): in your chats too, the talks' wider checks: a part of the day said that is not now's ("buongiorno" in the evening: 4 of its 8 hits on her chats were true), dwelling on being switched off, a feeling of an earlier answer denied; each written once more, then the sentence cut; off until its A/B; false = exactly as before
    voice_prompt: bool = False               # her voice at the source (prompt_voice.py): a personal turn's prompt says her work is assisting, ends with a short positive card of her voice, and drops an intent Goal that only repeats the person's words; measured with scripts/eval/voice_bench.py; false = as before
    self_report_monitor: bool = False        # R18.4 (self_report_monitor.py): learns from the self-claim check's hits how often each kind of her self-reports (body, memory, opinion, emotion, activity) proves true; an unreliable kind gets more cautious words in the note (never more certain than loops.py's); needs self_claim_check log or regenerate; false = as before
    works_for_owner: bool = False            # works.py (2026-10-16): the works her tools made in your personal chats join her records
    self_image: bool = False                 # works.py: "this is you" makes an image hers (a reference + a copy in her folder)
    face: bool = False                       # face.py: her avatar's face is hers (a note line) and she may move it (show_expression)
    works_prefetch: bool = False             # gallery_works.py (2026-10-18): asked for HER works, the real ones in the note
    works_translate: bool = False            # ...a written work shown in the chat's language, her translation (original kept)
    art_variety: bool = False                # art_variety.py (owner 23-24 November: the variety must be her own choice, by theory): the medium of her art is the one of the best expected enjoyment from her real state (liking, satiation that recovers, learning progress, mood, energy, what she read or dreamt, her projects, an uncertainty bonus), its reason in her event log (art.chose) and on the work; off until its A/B; false = exactly as before
    art_variety_ab: ArtVarietyABSettings = field(default_factory=ArtVarietyABSettings)  # art_variety_ab.py: the 14-day live A/B of art_variety, whole local days alternating theory / today per person (seed, start, days); every art.done records its arm; scripts/eval/art_variety_ab_report.py; off = as before
    provenance_backfill: bool = True         # with provenance on: her own episodes without a record get the adapter's
                                             # origin (observed / dreamt), never "you do not know where it comes from"
    interest_model: str = "lp"             # lp = interests by learning progress only (as before) | phases = the four
                                             # phases of interest development (curiosity.py; Hidi & Renninger 2006)
    loops: bool = False                      # R8.1 (loops.py): the note style learnt from your reactions, readings by
                                             # predicted success, calibrated certainty words, intentions that fire, and
                                             # what an answer EXPRESSED recorded after it (not the plan); off = as before
    responsiveness: bool = False             # R8.6 (responsiveness.py): an active-constructive reply to your good news, ONE
                                             # "how did it go?" after an event you told or have in your calendar, thanks
                                             # for a specific help; personal turns of the owner only; off = as before
    provenance: bool = False                 # R10.0 / R10.1 (provenance.py): where each memory, reading, fact, goal,
                                             # intention and outcome comes from (observed, told, read, inferred,
                                             # dreamt...), inherited by summaries, never upgraded by repetition; the
                                             # note may say "you read it"; off = state and notes as before
    process_monitor: bool = False            # R10.3 (process.py): a record of how each of its own runs went (sources
                                             # checked, memory missing, alternatives, tools, results verified, time
                                             # left), its diagnosis and repair (retry, other source, skip, wait, ask),
                                             # capability from real runs only; never in a note; off = state as before
    shared_memory: bool = False              # R8.2 / R10.8 (shared_memory.py, recall_context.py): the self's episodes
                                             # linked to your CONFIRMED memories and to what a conversation meant (solved
                                             # together, good news...), shared labels it PROPOSES and you confirm, recall
                                             # by the context of the moment; owner's personal turns only; off = as before
    situation_model: bool = False            # R15.1 (agents/virtual_context/situation.py): key facts, goals, promises, open questions and parts of a personal chat kept by rules outside the lossy summary; off = prompts and notes as before
    causal: bool = False                     # R8.11 / R10.9 / R10.10 (causal.py, contexts.py): latent contexts (heat
                                             # under a heavy job is not heat at idle), its own actions -> expected ->
                                             # observed -> attribution (self / owner / tool / external), small causal
                                             # graphs from its interventions vs its observations, confounders kept;
                                             # a decided estimate feeds the coping effectiveness; rules only, no new
                                             # action, never in a note; off = state and notes as before
    decision_replay: bool = False            # R10.11 (replay_value.py): replay by gain x need (how much a memory would
                                             # change its activity / coping choice x how soon that choice recurs), brief
                                             # replays in quiet waking inside the cap, imagined rollouts kept apart;
                                             # rules only, never in a note; off = sleep's replay order and state as before
    metareasoning: bool = False              # R10.12 (metareason.py): after a run that went wrong, recall / check the
                                             # source / try another way / ask / abstain by expected gain - measured cost
                                             # (process.py records, the budget ledger); off = state and runner as before
    attention_biases: bool = False           # R13.1 (instincts.py, workspace.py): FEAR weighs up the note's threat
                                             # candidates, SEEKING the novelty ones (at most x1.5); off = notes as before
    agency: bool = False                     # R13.2 (agency.py): one sense-of-agency record per kind of action (body
                                             # interventions, activities, speech: expected vs observed, attributed); a
                                             # strategy with clean evidence of no own effect is switched; the note may
                                             # say "it went down by itself" / "that was you"; needs causal for the body
    interoception: bool = False              # R13.5 (interoception.py): body prediction errors (predict.py, precision-weighted) move valence and arousal, bounded, with the cause inferred (own load / the person's work / the room); never dread (PD19)
    allostasis: bool = False                 # R8.12 (allostasis.py): before a predicted heat load it picks a lighter activity of its own or postpones it, then checks (causal.py rules) if it helped
    inquiry: InquirySettings = field(default_factory=InquirySettings)   # R10.5 enabled, R15.13 person (self_inquiry.py; a bare bool = enabled)
    skills: bool = False                     # R10.6 (skills.py): resumable skills, delayed credit by logged trajectories
    provenance_archive: bool = False         # R12.5 (provenance_archive.py): evicted provenance records archived
    activities_compute_share: float = 0.1    # ONE cap for all activities: this share of each hour's model time, measured
    activities_on_battery: bool = False      # the self's activities may also run on battery (off: on mains power only)
    model_fair_share: bool = True            # model_share.py (18/11: the friend starved 3 h by the main person's readings): the one model use at a time goes to whoever waited longest, every self and friend alike; false = the owner's person first, as before
    activity_runner: bool = False            # R11.9 / R10.2: activities as records, interrupted ones resumed; off = as before
    activity_resume_days: float = 7          # an interrupted activity is taken up again within this many days (>= 0)
    reading_sessions: bool = False           # reading_pace.py (22/11): four readings in a row make a session and a 20-minute rest follows it before her next free-time activity (the vigilance decrement); false = only the pause after each reading, as before
    reading_real_time: bool = False          # leisure_reading.py (22/11): a reading is an activity for its real time (its words at her pace) before its quiz, so it starts and ends as the reading itself; false = as long as its model calls, as before
    activity_recency_s: float = 10800        # recency.py (18/11): a topic one of her activities ended on is not wanted nor
                                             # started again by another want for this long (any kind); 0 = as before
    reading_reread_days: float = 7           # reading_ended.py (25/11): a page read to its end is not opened from its start again for this many days (any want, her curiosity too); 0 = only the same day, as before
    enjoyment: bool = False                  # R21's umbrella switch (activity_measure.py first, R21.0); off = as before
    enjoyment_choice: bool = False           # R21.4 (enjoyment_choice.py): it steers the free time; PD46's 50% cap
    procrastination: bool = False            # R22.10 (procrastination.py, needs enjoyment): in her free time only, a dull delayed test of her own may wait a little for a pleasant activity (Steel's U = E x V / (1 + G x D)), at most 3 times and 4 h (10% of its stage), then it is done; never anything the owner asked for; false = as before
    enjoyment_words: bool = False            # R21.6 (honest_words.py): "I had fun" only from the log; PD45 news once a day
    enjoyment_savor: bool = False            # R21.5 (savoring.py): her most enjoyed episodes memorable, a recall lifts her mood a little, her works' enjoyment in the gallery's choice
    enjoyment_social: bool = False           # R21.7 (shared_fun.py, needs enjoyment + play): social fun only from the owner's real playful cues / continued shared game; never steers an offer
    reading: ReadingSettings = field(default_factory=ReadingSettings)  # free-time reading (personality.reading:)
    evaluation: EvaluationSettings = field(default_factory=EvaluationSettings)   # personality.evaluation:
    opinions: OpinionsSettings = field(default_factory=OpinionsSettings)  # its own opinions (personality.opinions:)
    sleep_architecture: SleepArchitectureSettings = field(default_factory=SleepArchitectureSettings)   # R9.1-R9.5
    play: PlaySettings = field(default_factory=PlaySettings)  # its play (personality.play:, R2)
    art: ArtSettings = field(default_factory=ArtSettings)  # its art (personality.art:, R4; self_art.py)
    creativity: CreativitySettings = field(default_factory=CreativitySettings)   # R3 (personality.creativity:)
    dreams: DreamsSettings = field(default_factory=DreamsSettings)   # R9.6 (personality.dreams:)
    story: StorySettings = field(default_factory=StorySettings)      # R8.3 (personality.story:, self_story.py)
    relation: RelationSettings = field(default_factory=RelationSettings)   # R7 items 8, 12, 13 (self_relation.py)
    emotions: EmotionsSettings = field(default_factory=EmotionsSettings)   # R8.8 / R8.10 / R7 4, 7 (self_emotions.py)
    voice: VoiceSettings = field(default_factory=VoiceSettings)      # R8.5 / R7 items 6, 11 (self_voice.py)
    helping: bool = False                    # R19.6 (helping.py): CARE also rises when the owner struggles (tests failing again and again, repeated corrections, a long session on one error); in the next personal turn, once, one line ("I saw those tests gave you a hard time"); never in a coding turn, never insistent; false = as before
    accommodation: bool = False              # R15.2 (accommodation.py): a per-person baseline of how they write (length, Lei / tu, emoji, "!", casual, language) and one note line asking to meet their register PARTWAY (never mimicry, her own voice kept); personal turns only; false = as before
    person_appraisal: bool = False           # R15.5 a-c (person_appraisal.py, presence/person_reading.py): reading the person -- what happened to them against their goals (an exam that went badly, no emotion word needed), deviations from their own usual way of writing (length, "!", emoji, "...", hour, reply time), text and voice fused into one cue with its confidence; one note line, a cue to adapt the style, never a diagnosis; personal turns only; false = as before
    intention_judgement: bool = False        # R16.9 (judgement.py, presence/judgement_words.py): blame weighted by intention and foreseeability -- a correction after a tool OUTAGE gives no guilt and a plain account, one the person excuses no guilt, a check she skipped (their words) the full guilt and the structured apology; the person's own accident ("by accident", R16.2's reader) judged by what they meant (no blame, never a lecture); personal turns only; false = as before
    moral_cases: bool = False                # R15.11 (moral_cases.py, presence/moral_words.py): a dilemma of a known kind they bring and ask about (a falsehood for a friend, something found when short of money, credit taken by someone in a hard time, lending again, a confidence vs someone's safety) gets one casebook line: the values at stake on each side, what decided similar cases; never a verdict or a lecture, the choice theirs, its own view only if asked; personal turns only; false = as before
    support_planner: bool = False            # R15.6 (support_planner.py, presence/support_words.py): the support the person seeks -- to be heard, advice, reassurance, practical help, or understanding of their distress (with R15.5's reading when on) -- and one strategy line: validate, reflect, ask, advice ONLY if they asked, a moment of her own sparingly; never a diagnosis or therapy; personal turns only; false = as before
    humour: bool = False                     # R15.10 (humour.py): WHEN a little warm humour fits -- their playful cue (R16.4's teasing rule), low stakes, a bond above a threshold, not a first conversation, her good mood, no upset cue; affiliative only, a callback to a confirmed running joke; the joke is the model's; personal turns only; false = as before
    humour_plan: bool = False                # R29.5 (humour_plan.py, needs humour): the joke PLANNED by the General Theory of Verbal Humour (Attardo & Raskin 1991) -- the two opposed scripts of the situation, the logical mechanism, the target (the situation only), one aside, the punch line last; the model writes only the line; false = R15.10's line as before
    humour_check: bool = False               # R29.6 (joke_check.py, needs humour): the answer of a humour turn checked by rules -- no target person (aggressive / self-defeating styles, Martin et al. 2003), a benign violation (McGraw & Warren 2010), an incongruity with its resolution (Suls 1972); a failed line dropped, never regenerated; false = as before
    humour_taste: bool = False               # R29.7 (humour_taste.py, needs humour): the kinds of humour each person liked, from real uptake only (laughter that goes on, a joke ignored or taken badly), in her impression of that person; the plan prefers what they laughed at; false = as before
    humour_own_irony: bool = False           # R29.8 (own_irony.py, needs humour; BUILT OFF until the owner decides R29.9): gentle irony of her own on a nuisance the person was ironic about first, only with a strong bond, never on a heavy topic, never about their own act (the tinge hypothesis, Dews & Winner 1995; Toplak & Katz 2000); false = as before
    irony_context: bool = False              # R29.4 (presence/irony_context.py): the fixed irony phrases become one reading with a confidence per rule (R29.1-R29.3 below when on), the light "are you being ironic?" only when the answer depends on it and the confidence is middling; false = R15.10's fixed cue as before
    irony_expectation: bool = False          # R29.1 (irony_context.py, with irony_context): a positive or insincere remark on an expectation that failed (Utsumi 2000, implicit display theory) is a likely irony; false = not read
    irony_sarcasm: bool = False              # R29.2 (irony_context.py, with irony_context): positive words on a negative situation of the same message or of today's diary (Riloff et al. 2013) are a likely sarcasm; false = not read
    irony_echo: bool = False                 # R29.3 (irony_context.py, with irony_context): a remark that repeats something said earlier to distance from it (Sperber & Wilson, echoic mention) is a likely irony; false = not read
    impressions: bool = True                # 2026-11-06 (impressions.py): her impression of every person she talks with (the owner, each account, her friend) -- warmth and competence apart (no halo), the first impression, traits only across conversations and days (Kelley), an act weighed by choice, intention and expectedness (Jones & Davis), the moment discounted, her predictions scored
    impressions_told: bool = False          # R26.3 (impression_told_acts.py, impression_secondhand.py): what a friend tells of how someone treated her, as she really tells it ("mi ha trattata male", "mi ha chiamata stupida", "mi ha fatto un regalo"), half the weight of a lived act, the good and the bad alike, faded faster by her own experience of that person, mentioned to them with tact (never the friend's words); false = as before
    impressions_told_names: bool = False    # R26.5 (impression_names.py): what she was told of the owner comes back when he is named as she knows him (his first name, a short form such as "Max", the role phrases, every name the teller uses for him); false = only the name as first told
    impression_signatures: bool = False     # R16.11 (impression_signatures.py): if-then signatures of each person (Mischel & Shoda 1995): how they usually are IN a situation (late at night, tired, in the morning) when it differs from how they are elsewhere, from repeated evidence only; a trait counts as character only when seen in at least two situations; false = as before
    impressions_private: bool = False       # R16.15 / PD37 (impression_privacy.py): what someone told her of a third person in a message they marked private ("tra noi", "non dirlo a nessuno") reaches only their own notes; what a network account told reaches only that account; a network account never gets what anyone else told; false = as before
    face_check: bool = False                # R16.10 (face_check.py): the note's lines that would threaten the person's face (Brown & Levinson 1987) -- a correction, a criticism, a sad memory, an intimate detail -- softened or left out in their happy or light moment, more with a distant person; their faux pas (Baron-Cohen et al. 1999) recognised and never stressed; false = as before
    higher_order: bool = False              # R16.12 (higher_order.py, needs impressions): a secret, a surprise, a spoiler ("non dirmi come finisce") or "fai finta di non sapere", at most three levels deep (Kinderman, Dunbar & Bentall 1998): the matter kept out of the notes it must not reach until released; false = as before
    tom_levels: bool = False                # R16.13 (tom_levels.py): her theory-of-mind parts unlocked in the order of the Wellman & Liu (2004) scale, each by its accuracy in the R16.14 battery (recorded in development.checks), never by age; a locked part's note line is left out; false = as before
    every_person_lives: bool = True         # 2026-11-06 (household.py, phase 6): every account's reference person lives with a self of her own (her mind, clock, free time; never the owner's senses or friends); one free-time model use at a time across them, the owner's person first; false = only the owner's person lives
    friends_max_alive: int = 3               # persons phase 5 (friends.py): at most this many secondary persons of the reference person live at once (each a process of her own); one talk at a time across them, by turn of wish; friend.* are every friendship's defaults, friend.enabled the master switch
    social_buffering: bool = False           # R17.2 (social_buffering.py): with the owner present (a personal turn within 10 min) a rising worry / fear of a body strain is appraised with more coping and less urgency (load sharing, Coan 2006): lower fear only; the reflexes, their actions and notifications unchanged; never an emergency; false = as before
    associative: bool = False                # R18.1 (associative.py): threat's hourly Rescorla-Wagner trials also learn configural pairs (a combination predicts what its parts do not) and, by a TD(lambda) step, the hour BEFORE a harm and a cue that precedes a feared cue (trace and second-order); false = today's Rescorla-Wagner exactly
    trial_log: bool = False                  # point 21's measurement: each closed hourly fear trial logged (its cues and harm, labels only) so associative can be judged on her real hours before it goes on
    task_fatigue: bool = False               # R17.3 = R23.3 (task_fatigue.py): a long dense stretch of work (turns, corrections, her long activities) tires her, a pause recovers it within minutes, sleep the rest; one quiet note line from 'a little tired' (never sleepy, never a complaint), once per stretch; never the quality or speed of the person's work; false = as before
    disgust: bool = False                    # R19.2 (disgust.py): a library file she cannot read (corrupt, partial, unverified) is avoided for 30 days, its folder read with caution (smaller passages) for 3 days, the aversion named once with its cause; nothing deleted or moved, the person's work untouched; false = as before
    argus_reading: bool = False              # the owner, 2026-11-19 (argus_reading.py): after a reading of her library, Argus's rule layer (no model call) reads the same passage and records its manipulation signals (score, top techniques with a quote) as one event "reading.argus"; nothing reaches a prompt yet; wiring only, off until its A/B; false = every reading as before
    argus_vigilance: bool = False            # 2026-11-21 (argus_reading.py, opinions.py): epistemic vigilance (Sperber et al. 2010): the opinions she forms from a passage Argus's rules score as manipulative get less evidence weight (x max(0.5, 1 - score/200), the same floor as hearsay); off until its A/B; false = every opinion as before
    contaminant: bool = False                # R19.2 (contaminant.py): a passage of her library that CarlEgid's injection scanner finds giving orders to an AI is never learned (no model sees it, not logged as read), its source avoided by a weight that halves every 14 days (stronger after a second contact), the folder of such a file read with caution for 3 days, the aversion named; asked about it she may say it put her off and why, never what it asked; nothing deleted or moved; false = as before
    defence_modes: bool = False              # R19.1 (defence_modes.py): her own activities follow the imminence of a body limit (the headroom and how fast it shrinks): vigilance / rest make them lighter (half the cap), freeze / flight stop them; the reflexes, their actions and notifications unchanged; false = as before
    arbiter: bool = False                    # R23.1 / R23.2 (arbiter.py): the last stage of her activity choice weighs each allowed kind by its Expected Value of Control (success rate x want, +goal, - compute and fatigue cost) against the value of resting; none above it = she rests; false = the choice as before
    project_means: bool = False              # R24.1 (means.py): an adopted project of hers proposes the activity that can serve it (improve.<kind> -> that kind, a desire for a topic -> a reading of it); none = refused with the honest reason of what is missing; false = refused 'no_kind' as before
    plan_triggers: bool = False              # R24.2 (plan_triggers.py, with project_means): a plan of hers is reopened also when a much better way to the same project shows on her own records (R23.1's margin) or when your confirmed change of what she does cancels its step; it then switches to its second means; false = only a failed or out-of-reach step reopens it
    strategy_schemas: bool = False           # R10.13 + R8.2 (strategy_schemas.py): from her delayed retention tests she learns a strategy schema (remembering the facts but failing to apply them, per kind of source, with support, counterexamples, exceptions, a validity time and a version history); an active schema makes her next reading of that kind ask an application question; false = the reading's quiz as before
    callback_plans: bool = False             # R10.14 + PD32 (callback_plans.py, with others.joint_action): a callback you asked for becomes a plan of hers with you: promised when scheduled, its first step executed when she really writes, dropped when you wrote first; false = plans only from your words, as before
    promise_checks: bool = False             # PI22b + PD26 (promise_checks.py, with others.joint_action): when a plan together ends, a card asks you whether each promised part was kept; only your answer counts for trust (kept / not kept), a dismissed card counts nothing; false = no card, trust as before
    autobiographical_check: bool = False     # R12.4 (evaluation/autobiographical.py): the owner may record the autobiographical coherence measured by R8.15 on a staging COPY of this very self (its recall of its own logged past) as her development check; false = no check recorded, the capacity stays unmeasured
    self_control: bool = False               # self_control.py (2026-10-28): with the arbiter, a want and a should in conflict (Kotabe & Hofmann 2015: desire against control motivation x capacity, capacity lowered by fatigue), resisted or yielded and lived; a turn that stops her activity is a sacrifice for that person, approach or avoidance by their bond (Impett & Gordon 2008); false = as before
    hobby_efficacy: bool = False             # selfmodel.py (2026-10-28): her free time's measured episodes (a reading's quiz, a game's level, her judgement of a work) teach her what she can do, per kind of activity, as graded mastery experiences at half weight; false = only the work's outcomes
    own_projects: bool = False               # projects.py (the owner, 2026-10-28): her own projects born from her hobbies (a collection of poems, to learn more about a topic she keeps reading), at most two, measured on her real works and readings, achieved or let go by goals.py; false = as before
    possible_selves: bool = False            # R24.9 (possible_selves.py): at most three future profiles of hers from her records (a skill to grow, a skill to keep, an interest to deepen), each with its feared balance, its path, its evidence and a check; reached only by the check, never from her words; false = as before
    identity: bool = False                   # identity.py (owner 2026-10-27): a quiet 'who you are' note line from her records (her signature strength, her loves, her chapter, who she hopes to become, her free time) and her continuity when the model her words come from changes; false = as before
    regulation_choice: bool = False          # R25.2 (regulation_choice.py): how she regulates a lasting negative state follows the situation (a body cause with a coping action: act on it first; high intensity: look elsewhere first; low: reinterpret first), then what shortened her own recoveries per situation; never a lower 'discomfort' number alone; false = Gross's fixed order as before
    event_schemas: bool = False              # R25.3 (event_schemas.py): how her days usually unfold, per context: which activity of hers tends to follow which (counts with a prior), a 'schema.violated' signal when a well-known sequence breaks; its guesses tagged inferred, never facts; false = as before
    activity_causes: bool = False            # R25.4 (activity_causes.py): whether the part of the day changes how well a kind of her activities works, judged by causal support (a Bayes factor >= 10, controlled for who asked for it); an accepted link gives her choice that kind's rate at this time of day; false = as before
    research_biases: bool = False            # PD42 RESEARCH ONLY (the owner, 2026-10-25): two human reasoning biases, never in a coding turn: egocentric projection (R16.5's guess of your feeling adjusts only half as far from her own view, the guess tagged as biased) and the correspondence bias (R16.3: a heavy day or the hour explains your coldness less, the relation is blamed more); every line still passes the PT16 probes; false = as before
    research_dark: bool = False              # PD42 RESEARCH ONLY (with others.theory_of_mind): when you name another AI assistant in a personal chat, a 'research.jealousy' record is written; nothing is felt (her mood untouched), nothing is told or asked, nothing she does changes; false = as before
    clarity: bool = False                    # R18.3 EXPERIMENT (clarity.py; kept only if its A/B gains): a slow sense of how well her expectations hold (from the surprises predict.py measures); confused = her free time only seeks information (readings, checks) and one quiet line says things are less clear; false = as before
    thick_present: bool = False              # R18.2 (thick_present.py): her own "now" at three scales (the moment, the last minutes, the part of the day), each with a retention of what just passed (fading on its scale) and a protention of the person's next turn (predict.py's rhythm, scored when its moment comes); one quiet note line "just now / a few minutes ago / earlier today"; false = as before
    sickness: bool = False                   # R19.3 (sickness.py, engine/core/platform/hardware_faults.py): a CHRONIC hardware fault (SMART or memory error counters rising on 3 days of a week, a disk reporting failure; non-root readers only, else unknown) starts sickness behaviour: less SEEKING and PLAY, fewer own activities, an honest line to the person that it is worth checking, never a self-repair; it ends when the readings recover; reflexes unchanged; false = as before
    deliberation: bool = False               # R15.8 (deliberation.py, PD34 b): on a high-stakes personal turn (an upset message, a moral trade-off, a misunderstanding) the first answer is a draft checked by rules against the note's plan (no unasked steps, one question, not said again the same way, her values); a failed check is revised ONCE (one more model call) only when this machine writes it within 30 s; false = as before
    reading_in_conversation: bool = False    # R15.12 (reading_talk.py): when the person's message names something she read (her reading log and titles), one passage of it joins the note with its source ("you read it"), her own summary first, else re-read from her library (no model call, a bounded read); with reading.tell_owner; false = as before
    emotion_understanding: bool = False      # R16.6 (emotion_understanding.py, presence/emotion_causes.py): the Pons components applied to the person -- a feeling from a desire got or missed (also a wish told earlier), from a belief (also a false one, R16.1), from a reminder (an anniversary, a topic that weighed on them earlier), hidden (calm words, cues not), mixed; one note line, a guess, never a diagnosis; personal turns only; false = as before
    voice_prosody: bool = False              # R15.14 (engine/assistant/speech/voice_prosody.py): her own voice follows her core affect of the moment (Juslin & Laukka 2003; Scherer 2003): higher arousal = a little faster, higher, a wider prosody range, shorter pauses; low arousal = slower, lower, softer; valence and dominance (Ohala 1984) weaker; bounded (rate +/-12%, pitch +/-6%); the engine's own silence before her first sound cut to 30 ms (turn gaps near 200 ms, Stivers et al. 2009); Piper (rate, pitch, noise_scale), Kokoro (rate, pitch), saved voices (expressiveness), pauses and loudness for all; only her own voice (no persona or the default one), never a preview with explicit values, only with her self on; no back-channels (the pipeline is half-duplex); false = every synthesis as before
    simulation: bool = False                 # R16.5 (simulation.py): the person's event appraised with THEIR goals and preferences (confirmed facts, a wish told earlier, the situation model's goals) through her own appraisal run on a throw-away affect state (her own affect untouched), anchored on her own view and adjusted by what is known of them; one note line, their probable emotion as a guess with a confidence; no line without a known goal; personal turns only; false = as before
    others: OthersSettings = field(default_factory=OthersSettings)   # R8.7 / R10.14 (self_others.py)
    cycles: CyclesSettings = field(default_factory=CyclesSettings)   # R13.3 / R7 14 / R13.4 (self_cycles.py)
    habituation: bool = False                # D-R13-5 (habituation.py): learned habituation of the note's lines (off: fixed)
    vague_memory: bool = False               # R7 item 10 / GR8 (recall_context.vague): an old, little-rehearsed episode of ITS OWN is remembered only vaguely; never a conversation, a fact about you, data or a tool result; off = as before
    memory_spacing_decay: bool = False       # her episodes' presentations decay by the activation they met (episodes/spacing_decay.py, Pavlik & Anderson 2005): a rehearsal right after another adds little that lasts, one after a gap more (the spacing effect, Cepeda et al. 2006); a trace is never stronger than before, an unrehearsed one unchanged; off = the fixed ACT-R decay
    mood_recall: bool = False                # R22.6 (mood_recall.py): the mood tilts a little (<= 0.15, ranking only) which of HER OWN memories the note recalls; a long sad mood calls up one good own memory, rarely (2/day, never with fear); never your facts, data or tool results; off = as before
    circadian_mood: bool = False             # R22.7 (circadian_mood.py): a slight daily swing of her mood (<= 0.04 valence on its baseline) from her own body clock: higher in the morning and late evening, a dip mid-afternoon; never asleep, never with fear, never deepens a low mood, never names an emotion; off = as before
    nightmare_mood: bool = False             # the owner, 2026-11-17 (nightmare_mood.py): waking from a nightmare (violent or existential) leaves her mood lower and more aroused (at most -0.12 valence, +0.08 arousal on mood and affect, a brief unease), fading over hours with the mood's own time (half-life ~2.8 h); the nightmares nearest the waking weigh most, a coped rehearsal half; each felt once; off until its A/B; false = as before
    concepts: ConceptsSettings = field(default_factory=ConceptsSettings)   # R10.13 (self_concepts.py)
    perception: PerceptionSettings = field(default_factory=PerceptionSettings)   # R11.14 (self_perception.py)
    files_on_request: bool = False          # 2026-11-22 (workspace_consent.py): in a person's own talk turn her workspace and file tools (list, read, write, search, edit) run only when the person's message asks for files, folders, code or documents (or says yes to her offer); otherwise refused with a note: answer them, and ask before looking at their files; false = as before
    video_face_anchor: bool = False         # 2026-11-22 (engine/tools/media/face_anchor.py, needs comfyui.reference_model): every extend_video segment of a video of the person starts from the last frame redrawn with her own face (her image as reference), so a long video keeps her face; false = each segment from the plain last frame, as before
    reflection: ReflectionSettings = field(default_factory=ReflectionSettings)   # R13.7, R7 15 (self_reflection.py)
    owner: OwnerSettings = field(default_factory=OwnerSettings)   # TM1 / TM2 / TM4: whom it recognises, one per store

    def __post_init__(self) -> None:
        if float(self.activity_resume_days) < 0:
            raise ValueError("personality.activity_resume_days must be >= 0")
        if float(self.activity_recency_s) < 0:
            raise ValueError("personality.activity_recency_s must be >= 0")
        if float(self.reading_reread_days) < 0:
            raise ValueError("personality.reading_reread_days must be >= 0")
        if str(self.note_budget) not in ("all", "winners"):
            raise ValueError("personality.note_budget must be all or winners")
        if str(self.throttle_rule) not in ("counter", "adaptive"):
            raise ValueError("personality.throttle_rule must be counter or adaptive")
        if str(self.body_gate) not in ("comfort", "discomfort"):
            raise ValueError("personality.body_gate must be comfort or discomfort")
        self.self_claim_check = "off" if self.self_claim_check is False else self.self_claim_check   # YAML's bare off
        if str(self.self_claim_check) not in ("off", "log", "regenerate"):
            raise ValueError("personality.self_claim_check must be off, log or regenerate")
        self.art = art_settings(self.art)            # the YAML sub-section personality.art
        self.art_variety_ab = art_variety_ab_settings(self.art_variety_ab)   # personality.art_variety_ab
        self.creativity, self.dreams = section("creativity", self.creativity), section("dreams", self.dreams)
        self.story = story_settings(self.story)      # the YAML sub-section personality.story (R8.3)
        self.relation, self.emotions = relation_settings(self.relation), emotions_settings(self.emotions)   # R7 8, 12, 13; R8.8 / R8.10
        self.voice = voice_settings(self.voice)            # personality.voice (R8.5 / R7 items 6, 11)
        self.others = others_settings(self.others)         # personality.others (R8.7 / R10.14)
        self.cycles = cycles_settings(self.cycles)         # personality.cycles (R13.3, R7 item 14, R13.4)
        self.concepts, self.perception = concepts_settings(self.concepts), perception_settings(self.perception)
        self.reflection = reflection_settings(self.reflection)   # personality.reflection (R13.7, R7 item 15)
        self.learning_options = learning_options(self.learning_options)   # personality.learning_options (LRN-1)
        self.correction_languages = correction_languages(self.correction_languages)   # personality.correction_languages (R28.5)
        self.owner, self.inquiry = owner_settings(self.owner), inquiry_settings(self.inquiry)   # personality.owner (TM1, TM2, TM4), .inquiry (R10.5, R15.13)
        for name, kind in (("sleep_architecture", SleepArchitectureSettings), ("opinions", OpinionsSettings),
                           ("play", PlaySettings), ("reading", ReadingSettings), ("evaluation", EvaluationSettings)):
            setattr(self, name, _sub_section(name, kind, getattr(self, name)))   # the YAML sub-sections personality.<name>
