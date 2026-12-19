"""
Settings of the play-test bridge for real games (F070, engine/integrations/games/, docs/GAME_BRIDGE.md): the `games:`
section. CarlEgid plays and play-tests a Godot game through a restricted action protocol, on a scratch copy of the
project, in bubblewrap. Off by default: while `godot_bridge` is false nothing is imported, started or offered.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class GamesSettings:
    godot_bridge: bool = False               # F070: play-tests of Godot games through the bridge; OFF
    godot_path: str = ""                     # the Godot 4 program; "" = found on the PATH / ~/.local/bin
    allow_unsandboxed: bool = False          # run a game without bubblewrap (only where it is missing); OFF: refused
    frames: bool = False                     # downscaled frames from a private virtual display (Xvfb, software GL)
    runs_dir: str = ""                       # copies, episode logs and reports; "" = <data_dir>/games/runs
    keep_copy: bool = False                  # keep the scratch copy of the project after a run (logs always kept)
    max_project_mb: float = 1024             # a bigger project is not copied (refused)
    max_seconds: float = 120                 # wall-clock limit of one episode, start included; then the game is killed
    max_commands: int = 2000                 # commands one episode may send
    max_step_frames: int = 600               # physics frames one step may run
    max_episode_frames: int = 36000          # physics frames of one episode (10 minutes of game time at 60 fps)
    max_commands_per_second: int = 200       # rate cap, enforced by the client and by the bridge
