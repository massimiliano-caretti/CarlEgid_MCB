"""
Home safety (engine/assistant/home_safety; TODO_LIST HOME SAFETY HS0-HS10): incident sounds heard by the self's
microphone sense read as safety signals, one event model (suspicion / alarm, cooldown), a local log of labels.

OFF by default, and every part switched separately: off, nothing is registered, read or written (prompts, the tool
list and the start-up are byte-identical). NOT a medical or certified safety device; it never calls an emergency
number by itself, and no alert leaves this computer until the owner chooses who receives them (HS12 / HS15).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class HomeSafetySettings:
    enabled: bool = False                    # home safety on this computer: tools, panel state, the signals read (labels only, never a frame or a sound; not a medical or certified device)
    sense_sounds: bool = False               # incident sounds (a thud, glass, a scream...) from the self's hearing, YAMNet offline: needs personality.senses_microphone and personality.hearing_classes
    sense_pose: bool = False                 # falls from the skeleton (HS2): MediaPipe Pose in the agent's Python, offline, on the cameras of a camera_watch and (pose_webcam) the webcam; points only, never a frame
    sense_long_lie: bool = False             # the long lie (HS3): after a fall or a thud, the time on the floor of the skeleton; the alarm rises with it
    pose_webcam: bool = False                # while armed, the pose stream also watches this computer's webcam (it holds the webcam: the self's camera sense gives way)
    pose_fps: float = 0.0                    # frames a second given to the pose model (0 = chosen from the CPU: 3-10)
    pose_complexity: str = "auto"            # auto | lite | full | heavy (auto: lite up to 8 CPU cores, full above)
    pose_model_path: str = ""                # a PoseLandmarker .task file when MediaPipe has no bundled model ("" = fitness.pose_model_path)
    fall_drop: float = 0.3                   # the hip centre falls at least this share of the standing body height...
    fall_speed: float = 0.6                  # ... at least this many body heights a second...
    fall_window_s: float = 1.5               # ... within this time...
    lying_angle_deg: float = 45.0            # ... and ends lying: trunk at most this angle from the horizontal, or a box wider than tall
    floor_margin: float = 0.15               # lying counts as on the floor when the hip is within this share of the body height above the learned floor line (higher = a sofa / bed)
    long_lie_levels_s: list = field(default_factory=lambda: [30.0, 90.0, 180.0])   # seconds lying on the floor for alarm level 1, 2, 3
    long_lie_window_s: float = 20.0          # a person lying on the floor within this time after a thud / crash starts the timer
    voice_check: bool = False                # HS5: after a fall she asks aloud "Tutto bene?" on this computer's speakers and listens (TTS + STT, local); needs personality.senses_microphone
    check_listen_s: float = 7.0              # seconds she listens after asking
    check_attempts: int = 2                  # times she asks before "no answer" is an alarm
    cancel_words: list = field(default_factory=list)   # the person's own words that stop the check ("" = the defaults of the language: sto bene, tutto bene, annulla...)
    help_words: list = field(default_factory=list)     # the person's own words that alarm at once ("" = the defaults: aiuto, help, male...)
    sense_phrase: bool = False               # HS6: the distress phrase the person chose (distress_phrases), typed or said in a turn: a SILENT alarm, no model
    distress_phrases: list[str] = field(default_factory=list)   # the chosen phrases (empty = none: nothing matches); matched whole, case and accents ignored, never logged
    sense_gesture: bool = False              # HS6: the distress gesture (distress_gesture) held in front of a camera: on the skeleton streams of HS2 (a camera_watch, pose_webcam), started for it
    distress_gesture: str = ""               # "" (none) | "hands_on_head" | "arms_crossed": held for gesture_hold_s
    gesture_hold_s: float = 3.0              # the gesture counts once held this long
    sense_intrusion: bool = False            # HS7: a person in a camera_watch motion snapshot (local vision model, categories only) while armed "home empty"
    sense_interaction: bool = False          # HS8: aggression from two skeletons (fast approach, striking limbs, one down): a confirmation of an aggression sound only, never an alarm alone; two people a frame need pose_model_path (the Tasks API)
    interaction_min_score: float = 0.5       # an interaction reading is a suspicion from this score
    second_look: bool = False                # HS9: one frame of an alarm shown to the LOCAL vision model (a cloud model refused), its verdict and latency logged
    second_look_timeout_s: float = 90.0      # the second look is given up after this many seconds (logged as a timeout)
    alert_push: bool = False                 # alert path: Web Push to the trusted contacts (not built: waits for the owner's choice of contacts, HS12 / HS15)
    alert_telegram: bool = False             # alert path: Telegram to the trusted contacts (not built: waits for the owner's choice of contacts, HS12 / HS15)
    sound_min_score: float = 0.3             # an incident class is a suspicion from this score (after the media weight)
    media_weight: float = 0.5                # incident scores are multiplied by this while a TV, a radio, music or her own player plays
    cooldown_s: float = 120.0                # the same kind of signal within this time is logged as a repeat, not a new suspicion
    corroboration_s: float = 30.0            # two signals of different sources this close make an alarm (sound + pose, later)
    retention_days: int = 30                 # logged decisions older than this are dropped
    max_events: int = 2000                   # at most this many decisions are kept (the oldest go first)

    def __post_init__(self) -> None:
        if self.distress_gesture not in GESTURES:
            raise ValueError("home_safety.distress_gesture must be one of: " + ", ".join(repr(g) for g in GESTURES))
        if not isinstance(self.distress_phrases, list) or not all(isinstance(p, str) for p in self.distress_phrases):
            raise ValueError("home_safety.distress_phrases must be a list of phrases")


GESTURES = ("", "hands_on_head", "arms_crossed")      # the distress gestures of the skeleton (assistant/home_safety/gestures.py)
