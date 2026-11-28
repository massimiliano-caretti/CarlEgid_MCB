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
    snapshot_points: int = 30                  # restore points kept per chat (data/checkpoints/<chat>/remote/)
