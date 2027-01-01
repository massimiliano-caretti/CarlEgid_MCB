"""
Settings of the @carlegid bot on pull requests and issues (engine/integrations/forge/bot.py): a comment
"@carlegid <task>" on a watched repository, from the owner's forge account or an allow-listed one, starts a turn
whose reply waits in the results inbox as a draft. A base class of AgentSettings (agent.py), read as
`settings.agent.<name>` like every other agent setting.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ForgeBotSettings:
    # forge_bot: the watched repositories (Settings > Integrations > Pull request reviews) are polled for mentions of
    # the handle; False = no poll, no turn (the default)
    forge_bot: bool = False
    forge_bot_handle: str = "@carlegid"
    forge_bot_interval_s: float = 300            # how often each repository's comments are read (at least 60 s)
    # Forge accounts besides the owner's own (the one gh / glab is signed in with) whose mentions start a turn
    forge_bot_allow: list[str] = field(default_factory=list)
    # Per repository folder: true = the drafted reply is posted without the click (a comment only: code is never
    # pushed, a pull request never opened without the owner's click). Default: nothing is posted automatically
    forge_bot_autopost: dict[str, bool] = field(default_factory=dict)
    # Per repository folder: true = every new pull request gets a review drafted the same way (default off)
    forge_bot_review_on_open: dict[str, bool] = field(default_factory=dict)
