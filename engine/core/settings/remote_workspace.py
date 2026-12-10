"""Settings of the remote SSH workspace of a chat (engine/coding/remote): which hosts, how the connection is made."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RemoteWorkspaceSettings:
    """
    A chat bound to ssh://user@host/path works on that folder (engine/coding/remote/binding.py). Nothing is
    contacted until the owner binds a chat to a host of `hosts`; an empty list = no host can be bound.
    """
    # The allow-list: ~/.ssh/config aliases ("build-box") or [user@]host[:port] ("max@server.lan"); nothing else
    hosts: list[str] = field(default_factory=list)
    transport: str = "auto"                    # auto | system (the ssh client, ControlMaster) | asyncssh (if installed)
    known_hosts: str = "~/.ssh/known_hosts"    # checked with CarlEgid's own data/ssh/known_hosts (keys the owner accepted)
    connect_timeout_s: int = 15
    command_timeout_s: int = 600               # longest remote command (run_shell's timeout_s is clamped to it)
    control_persist_s: int = 600               # the kept connection closes after this many idle seconds
    output_bytes: int = 200_000                # stdout + stderr kept of one remote command
    snapshot_file_bytes: int = 2_000_000       # the largest remote file the edit tools change (its snapshot: undo)
    # PC-3.3 (owner 2026-12-10): rules = a remote command (run_shell, run_tests, shell_session run) goes through the
    # chat's permission rules exactly like a local one (allow / ask / deny rules, "always allow", full access, the
    # guardian), so headless runs, `carlegid batch` and the CI can use a remote folder | always = every remote command
    # asks, as before. A line that deletes or overwrites files always asks the explicit confirmation
    command_approval: str = "rules"
    snapshot_points: int = 30                  # restore points kept per chat (data/checkpoints/<chat>/remote/)
    # Named remote folders, name -> ssh://user@host/path or [user@]host:/path: `carlegid chat --remote NAME` and
    # `carlegid acp --remote NAME` (PC-3.3). A name never allows a host: it must be in `hosts` too
    folders: dict[str, str] = field(default_factory=dict)
