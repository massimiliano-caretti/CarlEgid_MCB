"""
One container per coding session (PC-3.1, sandbox.session_container, OFF by default).

With Podman or Docker present, the commands of a coding session (tests, scripts, shell commands, the persistent
terminal) run in ONE container that lives for the whole session: started at the first command that needs it,
reused by every later command and turn, stopped after sandbox.container_idle_s without use, when the chat is deleted
and when the engine stops. Bubblewrap stays the fallback, and the default.

  declared.py   the image the project declares: .devcontainer/devcontainer.json "image" (a "build" only when its
                image is already built), else .carlegid/sandbox.yaml (image, read-only mounts, env, setup commands
                run once per container), else agent.sandbox_container_image. Never pulled nor built by CarlEgid: a
                missing image keeps the session in bubblewrap, and the turn says how to get it (command and size)
  commands.py   the exact command lines (run -d, exec, the kill of one command, the cleanup)
  manager.py    the running containers: start, reuse, idle stop, cleanup at start of what a previous run left
  binding.py    how a sandbox plan uses the container (engine/sandbox/core/plan.py attach / prepare)
  runs.py       one command of run_sandboxed in the container (a timeout or a Stop kills it inside)
  report.py     the model's note, Settings > Programming, the live monitor's line

What the container sees: the project and the chat's working folder read-write at their own paths and nothing else
of HOME (HOME is the project's cache volume, where pip / uv / npm keep their downloads between sessions), the
declared read-only mounts, private /tmp. It runs as the user's uid/gid (Podman rootless), with no capabilities and no
new privileges, the sandbox's memory / process / file limits, and no network: a command that asks for the network
(with its reason, through the same permission step as with bubblewrap) runs in the session's networked twin, a
second container of the same image, folders and volume. The permission rules and the deletion guard apply exactly
as with bubblewrap: they work on the call and on the host's files, whatever runs the command.
"""
