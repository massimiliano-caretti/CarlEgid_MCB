"""The settings of the self's art (personality.art: engine/assistant/personality/art.py; TODO_PERSONALITY R4)."""

from __future__ import annotations

from dataclasses import dataclass, field

ART_MEDIA = ("poem", "drawing", "music")           # what it may make
ART_EXPERIENCES = ("text", "image")                # what it may read / look at


@dataclass
class ArtSettings:
    """
    The self's art (engine/assistant/personality/art.py, aesthetics.py, taste.py, art_activity.py; TODO_PERSONALITY
    R4): it reads texts about art and poems of its library, looks at the pictures of its library (the small model
    sees them; only local files), makes poems, SVG drawings and short melodies (LilyPond + a SoundFont, when installed),
    judges each one with a taste of its own that develops, keeps its works in a bounded gallery (data/personality/
    gallery) and may show one it likes in a personal chat. An activity KIND of the runner: it needs
    personality.activity_runner, the same gate and ONE compute cap. Never in coding turns, never to network users.
    Off = no call, no note line, no file, state as before.
    """
    enabled: bool = False                    # opt-in: art in its free time (and a work shown in personal chats)
    model: str = ""                          # the model that makes and looks; "" = the fast model (router.fast_model)
    max_compute_share: float = 0.05          # its own share of each hour (inside activities_compute_share)
    min_idle_s: float = 900                  # it starts only after the computer was idle this long (no turn, no job)
    want_min: float = 0.35                   # the art want (SEEKING / PLAY with openness, the rebound) to start
    rebound_hours: float = 12                # time constant of the rebound: the want grows while it has no art
    rest_minutes: float = 0                  # time constant of the want's return after an art run (0 = no rest)
    media: list = field(default_factory=lambda: list(ART_MEDIA))              # what it makes: poem, drawing, music
    experience: list = field(default_factory=lambda: list(ART_EXPERIENCES))   # what it reads / looks at: text, image
    produce_share: float = 0.5               # share of its art runs that MAKE a work (the rest read or look)
    gallery_max: int = 30                    # works kept (the least liked goes, to the works archive with its files)
    gallery_recent: int = 5                  # of those places, the newest works always keep this many (the others
                                             # stay the best liked; the owner, 21/11); 0 = liking alone
    show_in_chat: bool = True                # it may show ONE work it likes per personal conversation (never coding)
    show_min: float = 0.4                    # ...only a work it likes at least this much (liking in -1..1)
    tell_owner: bool = True                  # what it made or saw may come up in a personal conversation
    language: str = ""                       # the language of a work's title (and a poem): a code (it, en, fr...);
                                             # "" = English, as before
    read_topics: list = field(default_factory=lambda: ["poetry", "painting", "music", "sculpture", "architecture",
                                                        "poesia", "pittura", "musica", "scultura", "architettura"])

    def __post_init__(self) -> None:
        for name in ("max_compute_share", "want_min", "produce_share"):
            if not 0.0 <= float(getattr(self, name)) <= 1.0:
                raise ValueError(f"personality.art.{name} must be between 0 and 1")
        if not -1.0 <= float(self.show_min) <= 1.0:
            raise ValueError("personality.art.show_min must be between -1 and 1")
        if float(self.min_idle_s) < 0 or float(self.rebound_hours) <= 0 or int(self.gallery_max) < 1 \
                or float(self.rest_minutes) < 0 or int(self.gallery_recent) < 0:
            raise ValueError("personality.art: min_idle_s >= 0, rebound_hours > 0, rest_minutes >= 0, gallery_max >= 1, "
                             "gallery_recent >= 0")
        self.media, self.experience = list(self.media or []), list(self.experience or [])
        for name, allowed in (("media", ART_MEDIA), ("experience", ART_EXPERIENCES)):
            unknown = sorted(set(map(str, getattr(self, name))) - set(allowed))
            if unknown:
                raise ValueError(f"personality.art.{name}: unknown {', '.join(unknown)} (allowed: {', '.join(allowed)})")
        self.read_topics = [str(item) for item in self.read_topics or [] if str(item).strip()]


def art_settings(value) -> ArtSettings:
    """The YAML sub-section personality.art (a dict), checked for unknown keys."""
    if isinstance(value, ArtSettings):
        return value
    if value is None:
        return ArtSettings()
    unknown = sorted(set(value) - set(ArtSettings.__dataclass_fields__))
    if unknown:
        raise ValueError(f"Unknown settings in personality.art: {', '.join(map(str, unknown))}")
    return ArtSettings(**value)


@dataclass
class ArtVarietyABSettings:
    """
    The live A/B of personality.art_variety (art_variety_ab.py, docs/ART_VARIETY.md): while on and within its days,
    each person alternates whole local days between the theory choice ("theory") and today's choice ("today"), the
    first day's arm drawn from `seed` and the person, so the schedule is reproducible; every art.done (and art.chose)
    records its arm. personality.art_variety itself is not read while the A/B runs, and rules again after it.
    """
    enabled: bool = False
    seed: int = 20261124                     # the schedule's seed: the same seed, person and date give the same arm
    start: str = ""                          # the local date of its first day (YYYY-MM-DD); "" = any day it is on
    days: int = 14                           # its length in days from `start` (used only with a start)

    def __post_init__(self) -> None:
        if int(self.days) < 1:
            raise ValueError("personality.art_variety_ab.days must be >= 1")
        if self.start:
            from datetime import date

            try:
                date.fromisoformat(str(self.start))
            except ValueError as exc:
                raise ValueError("personality.art_variety_ab.start must be a date YYYY-MM-DD or empty") from exc


def art_variety_ab_settings(value) -> ArtVarietyABSettings:
    """The YAML sub-section personality.art_variety_ab (a dict, or a bare true / false), checked for unknown keys."""
    if isinstance(value, ArtVarietyABSettings):
        return value
    if value is None or isinstance(value, bool):
        return ArtVarietyABSettings(enabled=bool(value))
    unknown = sorted(set(value) - set(ArtVarietyABSettings.__dataclass_fields__))
    if unknown:
        raise ValueError(f"Unknown settings in personality.art_variety_ab: {', '.join(map(str, unknown))}")
    return ArtVarietyABSettings(**value)
