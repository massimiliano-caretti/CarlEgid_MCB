"""Domain agents' settings: the social sciences, music, society, Garmin and fitness, cooking, psychology, the
academic and teacher agents, personal finance, travel and translation (split from everyday.py, which keeps the
self's settings)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SocialScienceSettings:
    """
    Social-science domain agent "analyst" (engine/domains/humanities/social_science/agent.py, engine/domains/humanities/social_science). Nothing here
    changes a turn that does not use it; the agent itself is turned off with agent.domain_agents_disabled: [analyst].
    """
    modules_disabled: list[str] = field(default_factory=list)   # module keys turned off (e.g. [spss]); [] = all on
    timeout_s: int = 600                     # one R / PSPP / data-reading run in the sandbox
    seed: int = 42                           # fixed seed of every R script (reproducible classifications)
    max_rows: int = 200000                   # rows read from one table for an analysis (the rest are counted)


@dataclass
class MusicSettings:
    """
    Music domain agent (engine/domains/arts/music/agent.py, engine/domains/arts/music): singing, intonation, theory, practice and
    production tools. Nothing here changes a turn that does not use it; the agent itself is turned off with
    agent.domain_agents_disabled: [music]. Every value is computed by a program; nothing is installed or downloaded.
    """
    reference_a4: float = 440.0              # tuning reference (Hz) of the pitch / intonation tools
    intonation_tolerance_cents: float = 25.0 # a sung note within +- this many cents of the target is "in tune"
    pitch_backend: str = "auto"              # auto = librosa pYIN when installed, else CarlEgid's YIN; builtin | librosa
    max_analysis_s: float = 900              # longest part of a recording analysed (pitch, voice, key / tempo)
    loudness_target_lufs: float = -14.0      # mastering target when no platform / value is given (streaming default)
    process_timeout_s: float = 900           # time limit of one ffmpeg / Basic Pitch run
    stems_timeout_s: float = 3600            # time limit of one stems / karaoke separation (slow on a CPU)
    acoustid_lookup: bool = True             # music_identify may ask AcoustID online (always with the user's OK first)
    live_tuner: bool = False                 # More > Media > Live tuner: the microphone read in the browser, nothing sent


@dataclass
class ArgusSettings:
    """
    Argus, the forensic analyst of persuasion and manipulation (engine/domains/humanities/argus, docs/ARGUS.md): its
    tools in chat, through mcp-serve and its own MCP server (scripts/launch/argus_mcp.py). Nothing here changes a turn that
    does not use it.
    """
    model: str = ""                          # Ollama model of the passes; "" = the chat's model (MCP: ollama.default_model)
    depth: str = "full"                      # default depth: full (4 passes + sceptic) | fast (one call per chunk) | lexical (no model)
    chunk_words: int = 450                   # words per chunk of a long text (one sentence of overlap)
    max_words: int = 12000                   # longest text analysed in one call (longer: in parts)
    max_spans: int = 12                      # candidate passages one chunk may propose
    sceptic: bool = True                     # the devil's-advocate review of every finding (depth full)
    model_only_per_100: float = 2.0          # model findings no rule backs counted per 100 words (the rest: possible signals); 0 = all
    argument_pass: bool = False              # 2026-11-20 (arguments.py): each argument laid out (quotes), its inference kind and form checked, failures as findings; one more call per chunk; off until its A/B; false = analyses as before
    surface_guard: bool = True               # 2026-11-21 (guards.py): a surface marker (wording, modality, passive...) only the model saw and no rule backs -> a possible signal, not scored
    mention_guard: bool = True               # 2026-11-21 (guards.py): a technique NAMED near its quote ("that's circular reasoning") is discussed, not used -> a possible signal
    num_ctx: int = 8192                      # context of the passes' model calls
    save: bool = True                        # keep every analysis in data/argus/<user>/ (listable by id)


@dataclass
class SocietySettings:
    """
    The "Society & Culture" domain agent (engine/domains/humanities/society, engine/domains/humanities/society/tools.py): news digests from the user's
    sources (data/society/sources.json, editable in Settings > News sources, OPML import / export), the same story
    across outlets, articles (public content only), the strikes calendar, media-literacy checks. Offered only in the
    turns that need it; nothing here changes an unrelated turn.
    """
    # Personal values (D83): empty by default for everyone; each user writes theirs in config/settings.local.yaml
    local_area: str = ""                     # the user's town: local news, events (the local sources are marked in the list)
    region: str = ""                         # default region of the strikes calendar ("" = national strikes and all regions)
    province: str = ""                       # default province of the strikes calendar
    # Feeds of the user's local newspapers, added to the default sources as local ones: [{"name": ..., "url": ...}]
    local_sources: list[dict] = field(default_factory=list)
    digest_hours: float = 24                 # a digest covers the items of the last N hours (0 = everything in the feeds)
    items_per_source: int = 20               # newest items taken from each source
    article_chars: int = 4000                # most text of one article given to the model (paywalled: none)
    reading_history: bool = True             # remember the articles read (data/society/personal.json, this computer only)


@dataclass
class GarminSettings:
    """
    The "garmin" domain agent (engine/domains/everyday/garmin, engine/domains/everyday/garmin/tools/): the user's Garmin data in a local store
    (owner only, never sent to online models). Garmin Connect is used only after the user's OK (online consent) and
    only when the optional `garminconnect` library is installed; credentials are secrets (data/secrets), never here.
    """
    store_path: str = ""                     # SQLite store; "" = <data_dir>/garmin/health.sqlite3
    timezone: str = ""                       # IANA zone of the local days ("" = this computer's)
    max_hr: float = 0                        # max heart rate for the zones; 0 = the watch's profile / observed / Tanaka 208-0.7 age
    resting_hr: float = 0                    # resting heart rate; 0 = the median of the last 14 days
    zone_method: str = "max_hr"              # max_hr (% of max, Garmin's default) | hrr (% of heart-rate reserve)
    usb_paths: list = field(default_factory=list)   # extra folders where the watch is mounted (MTP mount points)
    usb_auto_import: bool = False            # import new FIT files by itself when the watch is plugged in
    usb_poll_s: int = 60                     # how often the watch folders are looked at (usb_auto_import)
    connect_max_days: int = 90               # most days one Garmin Connect sync reads
    live_max_minutes: float = 180            # a live heart-rate session stops by itself after this long
    cue_hold_s: float = 10                   # a new heart-rate zone is announced once it held this long...
    cue_interval_s: float = 30               # ...and at most this often


@dataclass
class FitnessSettings:
    """
    The "fitness" domain agent (engine/domains/everyday/fitness, engine/domains/everyday/fitness/tools/): programmes, training logs, 1RM,
    nutrition targets, body fat, powerlifting points, technique from video. Owner only; the training logs stay in
    <data_dir>/fitness (one folder per client). The exercise databases and the pose model are the user's downloads.
    """
    units: str = "kg"                        # weight unit of workout exports that do not say it (kg | lb)
    plate_increment_kg: float = 2.5          # smallest load jump for the suggested loads
    exercise_db_path: str = ""               # free-exercise-db dist/exercises.json; "" = ~/.local/share/carlegid/fitness/free-exercise-db/dist/exercises.json
    wger_data_path: str = ""                 # wger exerciseinfo JSON; "" = ~/.local/share/carlegid/fitness/wger/exerciseinfo.json
    pose_model_path: str = ""                # MediaPipe PoseLandmarker .task (only for MediaPipe without the bundled pose model)
    pose_max_fps: float = 15                 # frames per second analysed in a technique video
    pose_timeout_s: float = 600              # a technique video analysis stops after this long
    max_file_mb: int = 2048                  # larger exports (Apple Health export.xml can be several GB) are not read


def _default_staples() -> list[str]:
    return ["salt", "pepper", "water", "sale", "pepe", "acqua"]


@dataclass
class CookingSettings:
    """
    The "cooking" domain agent (engine/domains/everyday/cooking, engine/domains/everyday/cooking/tools.py): recipes, scaling and conversions,
    nutrition from the offline food-composition table (owned by this agent, used by Fitness and Biology too), diets
    and allergens, meal plans and the shopping list, the pantry (<data_dir>/cooking/pantry.csv), food safety and the
    home-preserving check. Owner only.
    """
    food_table: str = ""                     # CREA / CIQUAL / USDA FDC CSV or FDC folder; "" = biology.food_table, else data/cooking/food_table.csv
    expiry_warning_days: int = 3             # "expiring" lists pantry items expiring within this many days
    staples: list = field(default_factory=_default_staples)   # ignored when ranking recipes by the pantry
    max_file_mb: int = 50                    # larger recipe / pantry files are not read


def _default_emergency_numbers() -> list[str]:
    return ["112 (European emergency number)", "Italy: Telefono Amico 02 2327 2327",
            "US: 988 Suicide & Crisis Lifeline", "UK and Ireland: Samaritans 116 123"]


@dataclass
class PsychologySettings:
    """
    The "psychology" domain agent (engine/domains/humanities/psychology, engine/domains/humanities/psychology/tools/): decision support for a
    qualified professional (scales, criteria mapping, observation, drafts). Owner only, plus the network users the
    owner lists in professional_users. Cases are special-category health data: encrypted at rest in
    <data_dir>/psychology, never sent online.
    """
    key_file: str = ""                       # AES key of the cases; "" = ~/.config/carlegid/psychology.key (keep a copy)
    icd11_release: str = ""                  # WHO ICD-11 MMS release file (TXT / CSV / XLSX / JSON); "" = built-in subset
    dsm_file: str = ""                       # the professional's licensed DSM-5-TR copy (PDF / text); never bundled
    emergency_numbers: list[str] = field(default_factory=_default_emergency_numbers)   # shown with every risk alert
    professional_users: list[str] = field(default_factory=list)   # network users (ids) the owner opens the agent to
    observe_max_fps: float = 10              # frames per second analysed in a session video
    observe_timeout_s: float = 900           # a video observation stops after this long
    max_file_mb: int = 2048                  # larger recordings / transcripts / exports are not read


@dataclass
class AcademicSettings:
    """
    The "academic" domain agent (engine/domains/science/academic, engine/domains/science/academic/tools/): literature search on the public
    scholarly APIs, references (BibTeX / RIS / CSL-JSON, Zotero on this computer), LaTeX and venue checks, the review
    matrix, the claim check, peer review and deadlines. Owner only. No personal default: the contact e-mail and the
    folders of the earlier texts are empty until the owner sets them (settings.local.yaml).
    """
    sources: list = field(default_factory=lambda: ["openalex", "crossref", "arxiv"])   # default search sources
    max_results: int = 10                    # results per source when the model gives none (at most 50)
    contact_email: str = ""                  # sent to Crossref / OpenAlex as mailto (their polite pool); "" = not sent
    zotero_url: str = "http://127.0.0.1:23119"   # Zotero's local API (loopback only; Better BibTeX on the same port)
    zotero_data_dir: str = ""                # Zotero data folder holding zotero.sqlite; "" = ~/Zotero
    previous_texts: list = field(default_factory=list)   # folders of the owner's earlier papers for the overlap check
    overfull_min_pt: float = 1.0             # overfull boxes smaller than this are not reported
    latex_timeout_s: float = 600             # one build of a paper (all the passes)
    figure_timeout_s: float = 120            # one figure script


@dataclass
class TeacherSettings:
    """
    The "teacher" domain agent (engine/domains/humanities/teacher, engine/domains/humanities/teacher/tools/): lessons, courses, quizzes, flashcards
    with FSRS spaced repetition, study plans, memory and speed-reading techniques, open material from the web. The
    owner's, and the network users' with network_users; learner profiles, decks, quizzes and courses stay in
    <data_dir>/teaching/<user> (each user sees only their own).
    """
    network_users: bool = True               # users connected from the network may use it too (their own data only)
    language: str = "it"                     # language of the HTML pages (flashcards, quizzes, timers, course site): it | en
    retention: float = 0.9                   # FSRS desired retention: share of cards still remembered at their review
    new_cards_per_day: int = 20              # new flashcards introduced per day and deck
    cards_per_session: int = 30              # cards shown in one review session
    reading_wpm: int = 250                   # starting speed of the speed-reading trainer
    sources: list = field(default_factory=lambda: ["wikipedia", "wikiversity", "commons", "peertube", "youtube"])
    timeout_s: float = 20                    # per online source search


@dataclass
class PersonalFinanceSettings:
    """
    The "finance" domain agent (engine/domains/professional/finance, engine/domains/professional/finance/tools.py): budgets from bank
    files, loans, investments, Italian household taxes from versioned tables. Owner only; nothing is sent, transfer
    files are only written.
    """
    hicp_dataset: str = "prc_hicp_midx"     # Eurostat dataset of the monthly HICP index (inflation-adjusted values)
    hicp_item: str = "CP00"                 # COICOP item of that dataset: CP00 = all items
    hicp_unit: str = "I15"                  # index base of that dataset (I15 = 2015=100; ratios do not depend on it)
    timeout_s: float = 20                   # per ECB / Eurostat request
    max_file_mb: int = 200                  # larger bank exports / books are not read


@dataclass
class TravelSettings:
    """
    The "Travel & Shopping" domain agent (engine/domains/everyday/travel, engine/domains/everyday/travel/tools/): trips, tickets, public
    transport from GTFS feeds, travel documents, prices checked on the pages the browser showed, price watches. Owner
    only; every site is opened only after the user's OK for that site; it never logs in or pays.
    """
    gtfs_feeds: list = field(default_factory=list)   # GTFS .zip files of the user's transport companies (first = default)
    min_transfer_minutes: float = 3          # shortest change between two vehicles at the same station (journeys)
    max_file_mb: float = 50                  # larger tickets / mails / passes are not read


@dataclass
class TranslationSettings:
    """
    The "translation" domain agent (engine/domains/humanities/translation, engine/domains/humanities/translation/tools.py): translation memories,
    term bases, CAT / localisation files, documents, QA, local machine-translation drafts. Owner only; memories and
    term bases stay in <data_dir>/translation. Nothing here changes a turn that does not use it.
    """
    data_dir: str = ""                       # memories and term bases ("" = data/translation)
    fuzzy_threshold: int = 75                # lowest translation-memory match score (0-100) used to pre-translate / shown
    exact_match_final: bool = True           # a 100% memory match counts as reviewed (false: every memory match is a draft)
    mt_engine: str = "auto"                  # local machine-translation drafts: auto | argos | opus_mt | none
    opus_mt_dir: str = ""                    # OPUS-MT CTranslate2 models, one folder per direction ("" = ~/.local/opt/opus-mt)
    back_check_threshold: int = 60           # back-translation spot check: segments scoring below are flagged
    spot_check_segments: int = 20            # segments in a back-translation spot-check sample
