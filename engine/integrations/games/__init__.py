"""
Real games played and play-tested by CarlEgid (F070, docs/GAME_BRIDGE.md), behind games.godot_bridge (OFF).

The design: CarlEgid never drives a game through the screen or the operating system's input. A Godot 4 game (the
engine of the 3D games CarlEgid builds) gets OUR add-on, the CarlEgid bridge, in a scratch copy of its project; the
copy runs in bubblewrap (no network, only the copy writable) and the bridge speaks a restricted JSON-lines protocol
over stdin / stdout with a per-run token: press / release / hold the game's OWN InputMap actions that the game
declares in res://carlegid_bridge.json, step / pause / reset / time scale, and read only the observations the same
file declares. Time is lockstep (--fixed-fps, the tree paused between commands), so the same seed and the same
commands give the same episode, logged deterministically.

    godot_addon/carlegid_bridge/   the add-on (GDScript, MIT, ours): bridge.gd (the autoload), plugin.gd (editor)
    protocol.py                    the protocol's requests, answers and caps
    whitelist.py                   what a game allows (the declaration, checked as the bridge checks it)
    project_copy.py                Godot found, the scratch copy prepared (add-on, autoload, declaration)
    game_sandbox.py                the command line: bubblewrap, limits, a private Xvfb for frames
    client.py                      one request at a time, rate-capped, over stdio or loopback TCP
    runner.py                      GameSession: start, greet, commands under the caps, kill at the end
    episode.py                     the deterministic episode log
    checks.py                      reach / no_crash / no_errors / min_fps / state_equals
    policies.py                    scripted, or the main model choosing among the declared actions
    playtest.py                    run_playtest(): goal + policy + checks -> report
    tool_draft.py                  the schema of the model tool it would take (NOT registered: the owner's OK)
"""
