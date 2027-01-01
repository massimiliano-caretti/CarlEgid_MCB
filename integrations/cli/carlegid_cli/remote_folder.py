"""
A folder of another computer over SSH for the terminal chat and the editors (PC-3.3), like the browser chat's
"Remote folder" (engine/coding/remote/binding.py). Everything goes through the engine's own route
(POST /api/conversations/{id}/remote: owner only, the host must be in remote_workspace.hosts, its key checked):

  --remote TARGET            ask / run / chat and `carlegid acp`: the chat works on TARGET, written
                             host:/path, user@host:/path, ssh://user@host/path or a name of remote_workspace.folders
  --accept-host-key SHA256:  a host seen for the first time is bound only with the fingerprint the owner compared
                             with the server's own; in the terminal chat it is shown and asked instead ("yes")
  /remote [TARGET|off]       the REPL command: show, bind / move, or back to this computer
  ACP                        session/new and session/load take --remote, or params._meta.carlegid.remote of the
                             request (an editor's per-session choice); the editor's cwd is then not the code folder
--yes never accepts a host key: that stays the owner's explicit choice.
"""

from __future__ import annotations

import argparse
import urllib.parse
from typing import Any, Callable

from carlegid_cli.client import EngineError

SANDBOX_WORDS = {"bubblewrap": "bubblewrap", "firejail": "firejail", "off": "off (agent.sandbox: off)",
                 "none": "none on that host: its commands run without isolation (secret variables removed)",
                 "unknown": "not checked yet"}


class HostKeyUnknown(EngineError):
    """The host is not known yet: its fingerprint must be accepted first."""

    def __init__(self, message: str, fingerprint: str):
        super().__init__(409, message)
        self.fingerprint = fingerprint


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--remote", metavar="TARGET", help="work on a folder of another computer over SSH: host:/path, "
                        "user@host:/path, ssh://user@host/path or a name of remote_workspace.folders")
    parser.add_argument("--accept-host-key", dest="accept_host_key", metavar="FINGERPRINT", default="",
                        help="with --remote: accept this host key fingerprint (SHA256:...) of a new host")


def _path(conversation_id: str) -> str:
    return f"/api/conversations/{urllib.parse.quote(conversation_id)}/remote"


def bind(client: Any, conversation_id: str, target: str, accept: str = "") -> dict:
    """Binds the chat (moves it when it is bound already); HostKeyUnknown for a host not known yet."""
    current = client.get(_path(conversation_id)) or {}
    path = _path(conversation_id) + ("/move" if current.get("url") else "")
    state = client.post(path, {"url": target, "accept_host_key": accept or ""}) or {}
    if state.get("host_key") and not state.get("url"):
        key = state["host_key"]
        raise HostKeyUnknown(str(key.get("message") or "the host is not known yet"), str(key.get("fingerprint") or ""))
    return state


def unbind(client: Any, conversation_id: str) -> dict:
    return client.request("DELETE", _path(conversation_id)) or {}


def sandbox_text(isolation: dict | None) -> str:
    """The remote sandbox in a few words."""
    data = isolation or {}
    kind = str(data.get("kind") or "unknown")
    if kind == "container":
        return f"{data.get('runtime') or 'container'} container ({data.get('image') or '?'})"
    if kind == "refused":
        return f"commands refused: no Podman / Docker with the image {data.get('image') or '?'} there"
    text = SANDBOX_WORDS.get(kind, kind)
    return f"{text} ({data['error']})" if data.get("error") else text


def describe(state: dict) -> str:
    return f"remote folder: {state.get('url')}  sandbox: {sandbox_text(state.get('isolation'))}"


def bind_asking(client: Any, conversation_id: str, target: str, accept: str,
                ask: Callable[[str], str] | None) -> dict:
    """bind(); an unknown host is asked (ask: a line of input) or refused with the flag to accept it."""
    try:
        return bind(client, conversation_id, target, accept)
    except HostKeyUnknown as exc:
        if ask is None:
            raise EngineError(409, f"{exc.detail} To accept it: --accept-host-key {exc.fingerprint}") from None
        try:
            answer = ask(f"{exc.detail}\nKey fingerprint: {exc.fingerprint}\n"
                         "Accept this key? Type yes to go on: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in ("y", "yes", "s", "si", "sì"):
            raise EngineError(409, "host key not accepted: the chat stays on this computer") from None
        return bind(client, conversation_id, target, exc.fingerprint)


# --------------------------------------------------------------------------- #
# ask / run / chat
# --------------------------------------------------------------------------- #

def prepare(session: Any, args: argparse.Namespace, ask: Callable[[str], str] | None) -> None:
    """--remote: the chat (a new one if needed) bound before the first turn (EngineError when refused)."""
    target = str(getattr(args, "remote", None) or "").strip()
    if not target:
        return
    conversation_id = session.ensure_conversation()
    state = bind_asking(session.client, conversation_id, target, getattr(args, "accept_host_key", "") or "", ask)
    session.code_folder = None                        # one workspace per chat: the remote folder
    session.info(describe(state))


def command(session: Any, argument: str, ask: Callable[[str], str] | None) -> None:
    """/remote, /remote TARGET, /remote off."""
    target = argument.strip()
    if not target:
        if not session.conversation_id:
            session.info("this chat works on this computer (/remote host:/path binds it to a remote folder)")
            return
        state = session.client.get(_path(session.conversation_id)) or {}
        session.info(describe(state) if state.get("url") else "this chat works on this computer")
        return
    if target.lower() == "off":
        if session.conversation_id:
            unbind(session.client, session.conversation_id)
        session.info("this chat works on this computer again")
        return
    state = bind_asking(session.client, session.ensure_conversation(), target, "", ask)
    session.code_folder = None
    session.info(describe(state))


# --------------------------------------------------------------------------- #
# ACP
# --------------------------------------------------------------------------- #

def acp_target(server: Any, params: dict) -> str:
    """The remote folder of an ACP session: the request's _meta.carlegid.remote, else `carlegid acp --remote`."""
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    own = meta.get("carlegid") if isinstance(meta.get("carlegid"), dict) else {}
    return str(own.get("remote") or getattr(server, "remote", "") or "").strip()


def acp_bind(server: Any, session_id: str, target: str) -> str:
    """Binds the session's chat; the RpcError names the fingerprint to accept for a host not known yet."""
    from carlegid_cli.acp import INVALID_PARAMS, RpcError

    try:
        state = bind(server.client, session_id, target, getattr(server, "accept_host_key", "") or "")
    except HostKeyUnknown as exc:
        raise RpcError(INVALID_PARAMS, f"{exc.detail} Start `carlegid acp --remote {target} --accept-host-key "
                                       f"{exc.fingerprint}` after comparing it with the server's own.") from None
    except EngineError as exc:
        raise RpcError(INVALID_PARAMS, f"remote folder refused: {exc.detail}") from None
    server.log(describe(state))
    return str(state.get("url") or "")
