"""The friend (engine/assistant/friend_personality): CarlEgid's friend, a second synthetic person served over MCP."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FriendSettings:
    """
    CarlEgid's friend (the owner, 2026-10-27): a synthetic person with a whole mind of her own (the same
    personality engine as CarlEgid, her own data folder: her own log, memory and talks), an MCP agent that only
    CarlEgid reaches, privately. She never talks with the owner. Off = nothing runs and nothing changes.
    """
    enabled: bool = False
    model: str = ""                          # the model her words come from; "" = personality.reading.model, else
                                             # router.fast_model, else ollama.default_model
    language: str = "it"                    # the language the two friends talk in (it, en, fr, es, de...)
    data_dir: str = ""                       # her own folder; "" = <paths.data_dir>/<her id>
    carlegid_calls: list = field(default_factory=lambda: [2, 3])   # times a day CarlEgid seeks her (drawn each day)
    carlegid_turns: list = field(default_factory=lambda: [7, 15])  # the least and the most lines of such a talk; the end
                                             # is theirs (ending.py: wish, tiredness, a worn topic), never drawn
    friend_calls: list = field(default_factory=lambda: [2, 3])   # times a day she seeks CarlEgid, when she has news
    friend_turns: list = field(default_factory=lambda: [6, 10])
    min_idle_s: float = 900                  # the machine free this long (no chat, no job) before her window opens
    min_gap_s: float = 7200                  # at least this long between two talks
    wish_median_gap: bool = False            # urge.py: the usual gap between two talks (the set point of their wish to
                                             # talk) is the MEDIAN of their last gaps, as instincts.usual_gap_hours is
                                             # for the owner, not the mean that a night or an afternoon with the owner
                                             # pulls up (17 November: 5.3 h against 3.9 h); false = the mean, as before
    continuous_life: bool = True             # (the owner, 2026-10-28: "che anche lei abbia la sua vita come carlegid")
                                             # her process lives as long as CarlEgid's self is on: her heartbeat, sleep
                                             # and free time; talks happen inside it. False = the older windows: her
                                             # process only around a talk, live_s at most
    live_s: float = 1800                     # windows only: her process lives this long in a free window
    heartbeat_s: float = 60                  # her heartbeat while she lives
    reply_chars: int = 700                   # longest line of a talk
    call_timeout_s: float = 300              # one MCP call (a line of hers) at most this long
    bond: bool = False                       # their friendship grows: what each shares deepens with their talks (new,
                                             # growing, close), and their days (a week, a month...) are remembered
    social_self: bool = False                # each takes a self from the other: how the friend sees her (her words)
                                             # and what she read after the friend spoke of it (friend_personality/bond.py)
    group_chat: bool = False                 # point 31 (docs/GROUP_CHAT.md): the user, his person and her friends in
                                             # ONE chat, each answering as herself (off: she never talks with the owner)
    group_max_answers: int = 2               # answers to one user message in a group chat (the person's first)
    private_topics: list = field(default_factory=list)   # words of the owner's life CarlEgid never brings up with her
                                             # (e.g. ["salute", "famiglia"]); health, money, passwords, addresses
                                             # and documents never pass anyway (friend_personality/discretion.py)
