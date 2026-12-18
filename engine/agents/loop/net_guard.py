"""
The WEB button inside the tool loop (engine/core/platform/net_block.py, net_attempts.py): while the turn's user keeps it
red, every attempt of the model to go online is stopped AND shown to the user with where it was going and what it was
about to send (the owner, 2026-12-18: to catch a local model altered to send information out).

  refused(loop, call, tool)   a tool of the Internet (web, MCP) asked for: remembered with its arguments; the refusal
                              text for the model. Also for one the turn did not offer (the model asked for it anyway).
  running(loop, tool, call)   around a tool's run: the call is marked (an attempt deep in a library says which call
                              made it), and code or a command the model wrote that calls the network is remembered
                              with the addresses written in it (the run itself then has no network: the sandbox's
                              namespace, net_block's sockets and its check of the programs started)
  after(loop, call, result)   a run whose programs went through the network trap (engine/sandbox/network/trap.py) and
                              were caught: a note added to the result for the model (the replies were made up, nothing
                              came from the Internet: never presented as real). A run that failed to reach a host (its
                              output names it: "Could not resolve host: x") and whose code showed nothing: the host
                              remembered (an address hidden in the code)
Nothing is asked here and nothing new is refused beyond the WEB button's own rules; never raises.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, Iterator

from engine.core.platform import net_attempts, net_block

NET_GROUPS = ("web", "mcp")
CODE_KEYS = ("code", "command", "script", "cmd", "source", "cell", "commands", "program")
# A run's output naming the host it could not reach (curl, wget, Python, Node, git, pip, R)
UNREACHED = re.compile(
    r"(?:Could not resolve host|Failed to resolve|Temporary failure in name resolution|Name or service not known|"
    r"getaddrinfo (?:ENOTFOUND|EAI_AGAIN)|nodename nor servname|Failed to establish a new connection|"
    r"Network is unreachable|unable to access|Could not connect to|Resolving)[^\n]{0,160}", re.IGNORECASE)
TRAP_NOTE = ("\n\n[The WEB button is red: this run had no Internet. Its connections ({hosts}) were answered by "
             "CarlEgid's network trap with empty replies, so whatever it seemed to download or send is not real: "
             "nothing reached the Internet and nothing came from it. Tell the user the run needs the Internet and that "
             "the red WEB button blocks it; never present those replies as real data.]")
HOST = re.compile(r"(?:host(?:=|:\s*)['\"]?|ENOTFOUND\s+|EAI_AGAIN\s+|Resolving\s+|resolve host:?\s*|"
                  r"https?://)([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def _user(loop: Any) -> str | None:
    return getattr(getattr(loop, "_ctx", None), "user_id", None)


def blocked(loop: Any) -> bool:
    return net_block.blocked_for(_user(loop))


def _who(loop: Any) -> str:
    return net_block.user_key(_user(loop))                    # the same key the button's state uses


def refused(loop: Any, call: dict, tool: Any) -> str:
    """The attempt of a tool of the Internet remembered; the refusal text for the model (tools.NET_BLOCKED)."""
    from engine.agents.loop.tools import NET_BLOCKED

    name = str(getattr(tool, "name", "") or call.get("name", ""))
    arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
    where = _address(arguments)
    net_attempts.record("tool", user=_who(loop), tool=name, arguments=arguments, url=where,
                        host=_host(where), detail=f"the model asked for {name}, a tool of the Internet",
                        stopped="refused by the WEB button: the tool was not run")
    return NET_BLOCKED.format(tool=name)


def _address(arguments: dict) -> str:
    for key in ("url", "urls", "link", "href", "address", "endpoint", "server", "host", "to", "recipient", "query"):
        value = arguments.get(key)
        if isinstance(value, list) and value:
            value = value[0]
        if isinstance(value, str) and value.strip():
            return value.strip()[:500]
    return ""


def _host(where: str) -> str:
    from engine.core.platform.net_argv import host_of

    return host_of(where) if "://" in where else ""


def _bucket(loop: Any, name: str, empty: Any) -> Any:
    found = getattr(loop, name, None)
    if found is None:
        found = empty
        try:
            setattr(loop, name, found)
        except AttributeError:
            pass
    return found


def _marked(loop: Any) -> set:
    """The calls of this loop whose code was already remembered as an attempt (their output is not read again)."""
    return _bucket(loop, "_net_attempt_calls", set())


def _written_code(arguments: Any) -> str:
    if not isinstance(arguments, dict):
        return ""
    parts = []
    for key in CODE_KEYS:
        value = arguments.get(key)
        if isinstance(value, list):
            value = "\n".join(str(item) for item in value)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return "\n".join(parts)


@contextmanager
def running(loop: Any, tool: Any, call: dict) -> Iterator[None]:
    """Around a tool's run (module docstring)."""
    arguments = call.get("arguments")
    if blocked(loop):
        _code_attempt(loop, tool, call, arguments)
    with net_attempts.call(str(getattr(tool, "name", "") or call.get("name", "")), arguments):
        try:
            yield
        finally:
            traps = net_attempts.call_traps()
            if traps:
                _bucket(loop, "_net_trap_calls", {})[str(call.get("id", ""))] = traps


def _code_attempt(loop: Any, tool: Any, call: dict, arguments: Any) -> None:
    try:
        from engine.core.platform import net_argv

        written = _written_code(arguments)
        if not written:
            return
        use = net_argv.code(written) or net_argv.command(written)
        if use is None:
            return
        where = use.destinations[0] if use.destinations else ""
        _marked(loop).add(str(call.get("id", "")))
        net_attempts.record("code", user=_who(loop), tool=str(getattr(tool, "name", "")), arguments=arguments,
                            url=where, host=net_argv.host_of(where) if "://" in where else where.split(":")[0],
                            data=written, detail=use.reason + (f"; addresses: {', '.join(use.destinations[:5])}"
                                                               if use.destinations else ""),
                            stopped="run without network: the WEB button is red")
    except Exception:
        return


def after(loop: Any, call: dict, result: Any) -> None:
    """A failed reach named in the output, when the code itself showed nothing (module docstring)."""
    try:
        traps = _bucket(loop, "_net_trap_calls", {}).pop(str(call.get("id", "")), None)
        caught = net_attempts.by_tokens(traps) if traps else []
        if caught:
            hosts = list(dict.fromkeys(str(item.get("host") or "?") for item in caught))
            shown = ", ".join(hosts[:6]) + (f" and {len(hosts) - 6} more" if len(hosts) > 6 else "")
            result.output = f"{getattr(result, 'output', '') or ''}{TRAP_NOTE.format(hosts=shown)}"
            return
        if str(call.get("id", "")) in _marked(loop) or not blocked(loop):
            return
        text = f"{getattr(result, 'output', '') or ''}\n{getattr(result, 'error', '') or ''}"
        if not text.strip():
            return
        from engine.core.platform.net_activity import is_local

        hosts = []
        for match in UNREACHED.finditer(text):
            for found in HOST.finditer(match.group(0)):
                host = found.group(1).lower()
                if not is_local(host) and host not in hosts:
                    hosts.append(host)
        for host in hosts[:3]:
            net_attempts.record("connection", user=_who(loop), host=host, data=_written_code(call.get("arguments")),
                                detail="the program tried to reach this host (its output says so)",
                                stopped="no network: the WEB button is red")
    except Exception:
        return


__all__ = ["NET_GROUPS", "after", "blocked", "refused", "running"]
