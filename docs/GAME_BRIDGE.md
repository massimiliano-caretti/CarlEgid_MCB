# Real games: the CarlEgid bridge (F070)

CarlEgid plays and play-tests real games through a restricted action protocol in a test environment. It starts with
Godot 4, the engine of the 3D games CarlEgid builds. Behind `games.godot_bridge` (OFF by default): while it is off
nothing is imported, started or offered.

## The design

CarlEgid never drives a game through the screen or the operating system's input: no screenshots read back as
input, no synthetic mouse or keyboard events, nothing on the owner's desktop. A game is controlled ONLY through the
bridge, an add-on of ours that the game's own code hosts:

1. **The add-on** (`engine/integrations/games/godot_addon/carlegid_bridge/`, GDScript, MIT): `bridge.gd`, an
   autoload that stays inert (frees itself) unless the environment carries the run's token, which only CarlEgid's
   runner sets; `plugin.gd` lets the owner enable it in the Godot editor for his own projects.
2. **The game's declaration** (`res://carlegid_bridge.json`): which of its OWN InputMap actions a client may press,
   which observations it may read (a summary of the scene tree, chosen node properties, the keys of the state the game
   publishes, a downscaled frame), and optionally tighter caps. Everything not declared is refused, by CarlEgid and
   again by the bridge. A game without the file is never controlled; the owner may give the declaration for it (it
   is written into the scratch copy, never into his project).
3. **The protocol** (protocol 1, JSON lines, one request and one answer at a time): `hello` with the token first,
   then only `press`, `release`, `hold` (declared actions, analog strength 0..1), `step` (whole physics frames),
   `pause`, `time_scale` (0.1..4), `reset` (the current scene again, seed restored), `observe`, `info`, `quit`.
   No file or network access, no expression or script evaluation, no OS input: an unknown command is refused.
4. **The test environment**: a scratch copy of the project (symbolic links and version control left out, our
   add-on installed as the FIRST autoload) run by Godot in bubblewrap: system read-only, HOME / `/tmp` / `/run`
   hidden, only the copy writable, every namespace unshared (no network: the bridge talks over stdin / stdout), a
   minimal `/dev` (no GPU), an environment built from nothing (no secret, no session bus, no desktop display),
   CPU-time / file-size / open-file limits, killed with CarlEgid. Where bubblewrap is missing a run is refused
   unless `games.allow_unsandboxed` (then a loopback-only TCP listener, one client, the token, the limits).
5. **Lockstep time**: Godot runs with `--fixed-fps` (no real-time sync) and the tree paused between commands; a
   `step` runs exactly N physics frames. The same seed (the bridge seeds Godot's global random generator) and the
   same commands give the same episode, so the **episode log** (`episode.jsonl`: header, every command with its
   answer, the outcome; no wall-clock times, the frame as its SHA-256) compares by digest and replays command by
   command.
6. **Caps**: wall-clock seconds per episode (a watchdog kills the process group), commands per episode, commands
   per second (client and bridge), frames per step and per episode, bytes per line, project size.

## The play-test loop

`engine/integrations/games/playtest.py` `run_playtest(spec, policy, settings.games, runs_dir=...)`: a goal, a
policy and checks; the report (`report.json`) and the log stay in `<data_dir>/games/runs/<run>/`.

- **Policies**: `ScriptedPolicy` (decisions, each a list of commands), or `ModelPolicy`: the main model reads the
  observation as structured text and answers JSON constrained by a schema whose enums are the declared actions
  (`{"press": [...], "tap": [...], "frames": n}`), one call per decision.
- **Checks** (judged on observations and on how the game ended, never on what the model says): `reach` (a state key
  becomes true, or a node comes near a point, optionally `within_seconds` of game time), `no_crash`, `no_errors`
  (script or engine error lines), `min_fps` (frames simulated per wall-clock second while stepping), `state_equals`.
- An episode the bridge cuts short (time limit, the game gone) never passes.

From the command line (the switch must be on, in `config/settings.local.yaml`):

    python scripts/eval/game_playtest.py tests/fixtures/games/flag_runner --script plan.json \
        --checks '[{"kind": "reach", "state": "reached_flag", "within_seconds": 60}, {"kind": "no_crash"}]'

## Making a game ready

1. Copy `engine/integrations/games/godot_addon/carlegid_bridge/` into the project's `addons/` (optional: the runner
   installs it in the copy anyway) and enable the plugin, or let the runner add the autoload in the copy.
2. Add `carlegid_bridge.json` at the project root, e.g. the fixture's:

       {"protocol": 1, "actions": ["move_right", "move_left", "jump"],
        "observations": {"scene_tree": true, "nodes": {"Player": ["position", "velocity"]},
                         "state": ["reached_flag", "jumps"], "frame": true},
        "limits": {"max_step_frames": 300, "max_episode_frames": 3600}}

3. To publish game state, put a node in the group `carlegid_state` with a method `carlegid_state() -> Dictionary`;
   only the declared keys leave the game.

The fixture `tests/fixtures/games/flag_runner/` (run right, jump the wall, reach the flag) is driven end to end by
`tests/integration/test_game_bridge_godot.py` (skipped where Godot is missing).

## From the chat

With `games.godot_bridge` on, a request about a Godot game offers the tool `game_playtest`
(`engine/tools/code/game_playtest.py`): the project's folder, a goal, the checks, and who plays (the chat's model, or a
script). It asks before it starts, plays a sandboxed copy and answers with the report. With the bridge off the tool does
not exist.

## What is left

- Other engines (Unity, Unreal, web games) would need a bridge of their own with the same protocol.
