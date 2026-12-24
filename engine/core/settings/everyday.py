"""The everyday companions' settings: writing, history and presence (the domain agents' settings are in
domain_agents.py)."""

from __future__ import annotations

from dataclasses import dataclass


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
    camera_watch_note: bool = False          # the note also names the camera watches running (cameras, motion snapshots)
    home_state_note: bool = False            # ...and the home as last read from Home Assistant (local model only)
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

