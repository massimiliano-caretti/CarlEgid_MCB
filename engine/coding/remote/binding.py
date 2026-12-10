"""
A chat bound to a remote folder (conversations.remote_workspace, JSON {url, bound_at}): bind, unbind, move.

  bind    owner only (the API route), never for a network user. The host must be in the owner's allow-list
          (remote_workspace.hosts, hosts.py); its key is checked (host_keys.py): known goes on, a CHANGED key is
          refused, an unknown one stops with its fingerprint until the owner confirms exactly that fingerprint
          (accept_host_key); then the folder is resolved on the host (it must exist). The chat's local code folder
          is closed: one workspace per chat.
  unbind  the chat works on this computer again (only its background processes there are stopped).
  move    the handoff: the same chat (its whole history) bound to another allowed host / folder, with a note in the
          chat saying where it worked before and where it works now. The restore points of the old workspace stay
          listed but are not restored on the new one (snapshots.py); its background processes there stop.
The address may be ssh://user@host/path, [user@]host:/path or a name of remote_workspace.folders (address.expand).
A binding probes the host's sandbox programs (isolation.py); state() shows what the commands run in.

Each turn of a bound chat gets its RemoteWorkspace (workspace_for, ToolContext.remote): one per chat, kept between
turns (the files it read, the remote terminal's folder), over the pooled connection of its host (transport.py).
The turn note says the workspace is remote (turn_note).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.coding.remote import background, host_keys, hosts, isolation
from engine.coding.remote.address import RemoteAddress, RemoteAddressError, expand, parse
from engine.coding.remote.tools import always_asks
from engine.coding.remote.transport import RemoteTransportError, known_hosts_files, pool
from engine.coding.remote.workspace import RemoteOpError, RemoteWorkspace
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView

_WORKSPACES: dict[str, RemoteWorkspace] = {}
MAX_KEPT_WORKSPACES = 64


class BindingError(ValueError):
    """A binding refused (message for the user). kind: refused | host_key_unknown | host_key_mismatch | failed."""

    def __init__(self, message: str, kind: str = "refused", fingerprint: str = "", key_line: str = ""):
        super().__init__(message)
        self.kind = kind
        self.fingerprint = fingerprint
        self.key_line = key_line


# --------------------------------------------------------------------------- #
# Where things are
# --------------------------------------------------------------------------- #

def _settings(services: SettingsView) -> Any:
    return services.settings.remote_workspace


def own_known_hosts(services: SettingsView) -> Path:
    """CarlEgid's known_hosts: only keys the owner accepted in the binding dialog."""
    return Path(services.settings.paths.data_dir) / "ssh" / "known_hosts"


def _secrets_dir(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir) / "secrets"


def _transport(services: SettingsView, address: RemoteAddress) -> Any:
    files = known_hosts_files(_settings(services), own_known_hosts(services))
    return pool().get(address, _settings(services), files, _secrets_dir(services))


def stored(conversation: dict | None) -> dict:
    value = (conversation or {}).get("remote_workspace") or {}
    return value if isinstance(value, dict) else {}


def address_of(conversation: dict | None) -> RemoteAddress | None:
    url = stored(conversation).get("url")
    try:
        return parse(url) if url else None
    except RemoteAddressError:
        return None


def isolation_state(address: RemoteAddress, agent: Any) -> dict[str, Any]:
    """The remote sandbox of a host as last probed (kind "unknown" before the first probe)."""
    tools = isolation.cached(address, agent)
    choice = isolation.choose(agent, tools) if tools is not None else None
    return isolation.describe(choice, tools, isolation.cached_error(address))


def state(conversation: dict | None, agent: Any = None) -> dict[str, Any]:
    """What the routes answer: {url, bound_at, host, root, isolation} ("" when the chat works on this computer)."""
    address, binding = address_of(conversation), stored(conversation)
    return {"url": address.url if address else "", "bound_at": binding.get("bound_at", "") if address else "",
            "host": address.target if address else "", "root": address.root if address else "",
            "isolation": isolation_state(address, agent) if address and agent is not None else None}


async def probe(services: SettingsView, address: RemoteAddress) -> dict[str, Any]:
    """Probes the host's sandbox programs again (Settings, a new binding); the error stays in the state."""
    try:
        await isolation.host_tools(_transport(services, address), address, services.settings.agent, refresh=True)
    except RemoteTransportError:
        pass
    return isolation_state(address, services.settings.agent)


# --------------------------------------------------------------------------- #
# The turn's workspace
# --------------------------------------------------------------------------- #

def workspace_for(services: SettingsView, conversation: dict | None, restricted: bool = False) -> RemoteWorkspace | None:
    """The chat's RemoteWorkspace for this turn; None = it works on this computer (never for a network user, never
    for a host no longer in the allow-list)."""
    address = address_of(conversation)
    if restricted or address is None or not hosts.allowed(services.settings, address):
        return None
    conversation_id = str(conversation["id"])
    kept = _WORKSPACES.get(conversation_id)
    if kept is not None and kept.address == address:
        return kept
    workspace = RemoteWorkspace(conversation_id, address, _transport(services, address), _settings(services))
    _WORKSPACES[conversation_id] = workspace
    while len(_WORKSPACES) > MAX_KEPT_WORKSPACES:
        _WORKSPACES.pop(next(iter(_WORKSPACES)))
    return workspace


def turn_note(workspace: RemoteWorkspace | None) -> str:
    """The turn note's line of a remote chat (model-facing, English); "" otherwise."""
    if workspace is None:
        return ""
    asks = "every remote command asks the user first" if always_asks(workspace) else \
        "remote commands follow the chat's permission rules, and one that deletes or overwrites files asks first"
    return (f"## Remote workspace\nThis chat works on the remote folder {workspace.address.url} over SSH, not on this "
            f"computer: read_file, write_file, edit_file, multi_edit, list_directory, find_files, search_code take "
            f"paths relative to {workspace.root} (never outside it), and run_shell, shell_session (with its background "
            f"processes: start, logs, stop, list), run_tests run there, in the sandbox the host has; {asks}. "
            f"undo_changes reverts the remote edits; remote commands cannot be undone.")


# --------------------------------------------------------------------------- #
# Bind, unbind, move
# --------------------------------------------------------------------------- #

async def verify_host(services: SettingsView, address: RemoteAddress, accept_fingerprint: str = "") -> str:
    """known (or accepted now by the owner); BindingError for an unknown key not confirmed, or a changed one."""
    transport = _transport(services, address)
    try:
        host, port = await transport.resolve()
        offered = await transport.scan_keys(host, port)
    except RemoteTransportError as exc:
        raise BindingError(msg("The host key of {host} cannot be read: {error}", host=address.host, error=str(exc)),
                           "failed") from None
    if not offered:
        raise BindingError(msg("The host key of {host} cannot be read: {error}", host=address.host,
                               error="no key offered"), "failed")
    files = known_hosts_files(_settings(services), own_known_hosts(services))
    checked = host_keys.check(files, host, port, offered)
    line = f"{host_keys.entry_name(host, port)} {checked.offered.key_type} {checked.offered.blob}" if checked.offered else ""
    if checked.status == host_keys.MISMATCH:
        raise BindingError(msg("Refused: the host key of {host} is not the one in known_hosts (it changed, or "
                               "someone is in the middle). Check the server's key and fix known_hosts by hand.",
                               host=host), "host_key_mismatch", checked.fingerprint, line)
    if checked.status == host_keys.UNKNOWN:
        if not accept_fingerprint or accept_fingerprint.strip() != checked.fingerprint:
            raise BindingError(msg("The host {host} is not known yet. Its key's fingerprint is {fingerprint}: "
                                   "compare it with the server's own before accepting it.", host=host,
                                   fingerprint=checked.fingerprint), "host_key_unknown", checked.fingerprint, line)
        host_keys.accept(own_known_hosts(services), host, port, checked.offered)
    return host_keys.KNOWN


async def bind(services: ConversationStorage, conversation: dict, url: str, accept_host_key: str = "",
               restricted: bool = False) -> dict[str, Any]:
    """Binds the chat to ssh://user@host/path (see the module docstring); returns the new state."""
    if restricted:
        raise BindingError(msg("Remote workspaces are reserved to the owner of this computer"))
    try:
        address = parse(expand(url, dict(getattr(_settings(services), "folders", None) or {})))
    except RemoteAddressError as exc:
        raise BindingError(str(exc)) from None
    if not hosts.allowed(services.settings, address):
        raise BindingError(msg("The host {host} is not in remote_workspace.hosts: the owner adds it there first",
                               host=address.target))
    await verify_host(services, address, accept_host_key)
    workspace = RemoteWorkspace(str(conversation["id"]), address, _transport(services, address), _settings(services))
    try:
        real = await workspace.real_root()
    except (RemoteOpError, RemoteTransportError) as exc:
        raise BindingError(msg("The remote folder cannot be used: {error}", error=str(exc)), "failed") from None
    address = address.with_root(real) if real.startswith("/") and real != "/" else address
    binding = {"url": address.url, "bound_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    services.conversations.update_conversation(conversation["id"], remote_workspace=binding, code_folder="")
    _WORKSPACES.pop(str(conversation["id"]), None)
    await probe(services, address)                  # the remote sandbox it allows, shown at once (Settings, the card)
    return state(services.conversations.get_conversation(conversation["id"]), services.settings.agent)


async def unbind(services: ConversationStorage, conversation: dict) -> dict[str, Any]:
    """The chat works on this computer again; its background processes on the host stop (nothing else is touched)."""
    await background.close_conversation(str(conversation["id"]))
    services.conversations.update_conversation(conversation["id"], remote_workspace="")
    _WORKSPACES.pop(str(conversation["id"]), None)
    return state(services.conversations.get_conversation(conversation["id"]), services.settings.agent)


async def move(services: ConversationStorage, conversation: dict, url: str, accept_host_key: str = "",
               restricted: bool = False) -> dict[str, Any]:
    """The handoff: the chat bound to another host / folder, its history kept, a note added to the chat."""
    before = state(conversation)["url"]
    after = await bind(services, conversation, url, accept_host_key, restricted)
    if after["url"] != before:
        await background.close_conversation(str(conversation["id"]), keep_url=after["url"])
        note = (msg("This chat moved from {before} to {after}: from here on its files and commands are on the new "
                    "workspace.", before=before, after=after["url"]) if before else
                msg("This chat now works on {after}.", after=after["url"]))
        services.conversations.add_message(conversation["id"], "assistant", note)
    return after
