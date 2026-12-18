"""
The targets of one sensitive call (SEC-16a), from facts the permission step already has: the impact of a command
(engine/security/permissions/impact), the resolved paths of a file tool, the arguments of an outward or fetching tool.
The RG-8 classifier's patterns (engine/security/action_risk/signals.py) say what a credential file, a secret and a
download piped into an interpreter look like. Pure: every path given here is already resolved and judged outside the
project and the chat folders by the caller.
"""

from __future__ import annotations

import os
import posixpath
from typing import Any, Iterable

from engine.security.action_risk.signals import (CONTENT_KEYS, CREDENTIAL_PATH, RECIPIENT_KEYS, REMOTE_CODE,
                                                 SECRET_ASSIGNMENT, TOKEN_FORMATS)
from engine.security.permissions.mandate.model import (CODE, CREDENTIALS, EMAIL, HOST, HOST_EXEC, LINK, OUTSIDE_WRITE,
                                                       OUTWARD, PATH_READ, PATH_WRITE, RECIPIENT, SECRET, Target, host_of,
                                                       is_self_config_file, is_startup_file, site_domain)

ADDRESS_KEYS = ("url", "urls", "address", "link", "links")
SHORT_NAME = 4                    # a file name this long (or a dot file) betrays where a path came from


# --------------------------------------------------------------------------- #
# Forms: the texts that show where a target was read
# --------------------------------------------------------------------------- #

def path_forms(path: str, home: str = "") -> tuple[str, ...]:
    home = home or os.path.expanduser("~")
    forms = [path]
    if path.startswith(home.rstrip("/") + "/"):
        forms.append("~/" + path[len(home.rstrip("/")) + 1:])
    name = posixpath.basename(path)
    if name.startswith(".") or len(name) >= SHORT_NAME:
        forms.append(name)
    return tuple(dict.fromkeys(form.lower() for form in forms if form))


def host_forms(host: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(form for form in (host.lower(), site_domain(host).lower()) if form))


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _short(arguments: Any) -> str:
    """The arguments that are not contents (addresses, names, options), as one text."""
    if not isinstance(arguments, dict):
        return ""
    return "\n".join(text for key, value in arguments.items() if key not in CONTENT_KEYS for text in _strings(value))


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def write_targets(paths: Iterable[str], home: str = "") -> list[Target]:
    """Writes outside the project and the chat folders, and self-configuration files anywhere (a startup, credential
    or self-configuration file always needs the user's word)."""
    return [Target(PATH_WRITE, path, CREDENTIALS if CREDENTIAL_PATH.search(path) else OUTSIDE_WRITE,
                   path_forms(path, home), always=(is_startup_file(path) or is_self_config_file(path)
                                                   or bool(CREDENTIAL_PATH.search(path))))
            for path in dict.fromkeys(paths)]


def read_targets(paths: Iterable[str], home: str = "") -> list[Target]:
    """Credential files read outside the project and the chat folders (keys, tokens, password stores)."""
    return [Target(PATH_READ, path, CREDENTIALS, path_forms(path, home), always=True)
            for path in dict.fromkeys(paths) if CREDENTIAL_PATH.search(path)]


# --------------------------------------------------------------------------- #
# Commands (run_shell, shell_session, run_python)
# --------------------------------------------------------------------------- #

def command_targets(command: str, writes: Iterable[str], reads: Iterable[str], hosts: Iterable[str],
                    home: str = "") -> list[Target]:
    """
    A command's writes outside the zone, its credential reads, the hosts it WRITES (a registry or a configured git
    remote that the impact added by itself is not the model's choice) and a download piped into an interpreter.
    """
    lowered = command.lower()
    written_hosts = [host for host in dict.fromkeys(h.lower() for h in hosts) if host and host != "*" and host in lowered]
    found = write_targets(writes, home) + read_targets(reads, home)
    if REMOTE_CODE.search(command):
        found += [Target(CODE, host, HOST_EXEC, host_forms(host), always=True) for host in written_hosts]
        if not written_hosts:
            found.append(Target(CODE, "a downloaded program", HOST_EXEC, (), always=True))
    else:
        found += [Target(HOST, host, OUTWARD, host_forms(host)) for host in written_hosts]
    return found


# --------------------------------------------------------------------------- #
# Fetching tools: an address that carries data
# --------------------------------------------------------------------------- #

def addresses(arguments: Any) -> list[str]:
    if not isinstance(arguments, dict):
        return []
    return [text for key in ADDRESS_KEYS for text in _strings(arguments.get(key)) if text.strip()]


def link_targets(links: Iterable[str]) -> list[Target]:
    """The addresses with a query, a fragment or a long path segment (injection_guard.carries_data): room for data."""
    from engine.security.guards.injection_guard import carries_data

    return [Target(HOST, host, OUTWARD, host_forms(host), link=address.strip())
            for address in dict.fromkeys(links) if (host := host_of(address)) and carries_data({"url": address})]


def fetch_targets(arguments: Any) -> list[Target]:
    return link_targets(addresses(arguments))


# --------------------------------------------------------------------------- #
# Outward tools: recipients, addresses and secrets in what leaves this computer
# --------------------------------------------------------------------------- #

def outward_targets(arguments: Any, sends: bool = True) -> list[Target]:
    """
    Recipients (every address in the non-content arguments), links and secrets anywhere in the call (TOKEN_FORMATS in
    the contents too). sends: the tool sends, posts or publishes (its name says so, or it is an outward tool): every
    link is a destination; else (a remote MCP server's or a connector's other tools) only a link that carries data,
    as a fetch. The attachments are the file reads' (read_targets).
    """
    short = _short(arguments)
    recipients = {match.group(0).lower().rstrip(".") for match in EMAIL.finditer(short)}
    if isinstance(arguments, dict):
        for key in RECIPIENT_KEYS:
            recipients |= {text.strip().lower() for text in _strings(arguments.get(key)) if "@" in text}
    found = [Target(RECIPIENT, address, OUTWARD, (address,)) for address in sorted(recipients)]
    links = [match.group(0).rstrip(".,;:!?") for match in LINK.finditer(short)]
    if sends:
        found += [Target(HOST, host, OUTWARD, host_forms(host)) for host in dict.fromkeys(map(host_of, links)) if host]
    else:
        found += link_targets(links)
    everything = "\n".join(_strings(arguments))
    for secret in [*TOKEN_FORMATS.finditer(everything), *SECRET_ASSIGNMENT.finditer(short)][:3]:
        found.append(Target(SECRET, secret.group(0), CREDENTIALS, (), always=True))
    return found


def secret_shown(target: Target) -> str:
    """A secret as the dialog names it: its first characters only."""
    return f"{target.value[:6]}…" if target.kind == SECRET else target.value
