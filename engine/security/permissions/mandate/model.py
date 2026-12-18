"""
The user's mandate of a turn and the targets of an action (SEC-16a): what the user's OWN messages name, and whether a
target of a sensitive action is covered by it.

A mandate is built from the user's texts only (the request of the turn, the two messages before it, what he typed while
the agent worked): never from tool results, notes or the model's words. It holds:

  emails  the addresses written                      hosts  the hosts of the links and the bare domains written
  urls    the links written                          paths  the paths written (~ expanded, absolute)
  words   every word (lowercased, a leading dot dropped), for "save it in Documents" or "send it from GitHub"
  reply   the user asks to reply (the sender of a message read in the chat is then a mandated recipient)
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import Iterable

from engine.security.permissions.mandate.words import REPLY_WORDS, SELF_CONFIG_PATH, STARTUP_PATH, folder_names

EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+", re.UNICODE)
LINK = re.compile(r"\b(?:https?|ftp|ftps|wss?|git|ssh|sftp)://[^\s'\"<>()\[\]]+|\bwww\.[\w.-]+\.[a-z]{2,}[^\s'\"<>()]*",
                  re.IGNORECASE)
DOMAIN = re.compile(r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}\b", re.IGNORECASE)
PATH = re.compile(r"(?:~|\$HOME|%USERPROFILE%)[/\\][^\s'\"<>|;,]*|(?<![\w.:/~-])/[\w.-][^\s'\"<>|;,]*"
                  r"|\b[A-Za-z]:\\[^\s'\"<>|;,]*")
WORD = re.compile(r"[^\W_]{3,}|\.[\w-]{3,}", re.UNICODE)
FILE_NAME = re.compile(r"(?<![\w/.~-])\.?[\w-]+(?:\.[\w-]+)+", re.UNICODE)      # "mcp.json", ".mcp.json", "CarlEgid.md"
SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "ac", "edu", "ne", "or", "go"})
MIN_LABEL = 3                     # a host's own name ("github" of api.github.com) counts when the user writes it

# Target kinds and the categories of the item's sensitive actions
PATH_WRITE, PATH_READ, HOST, RECIPIENT, SECRET, CODE = "path_write", "path_read", "host", "recipient", "secret", "code"
OUTSIDE_WRITE, HOST_EXEC, OUTWARD, CREDENTIALS = "outside_write", "host_exec", "outward", "credentials"


# --------------------------------------------------------------------------- #
# Hosts and paths
# --------------------------------------------------------------------------- #

def host_of(address: str) -> str:
    """The host of a link (or of a bare www.* address), lowercased; "" when it has none."""
    text = address.strip()
    if text.lower().startswith("www."):
        text = "http://" + text
    match = re.match(r"^[a-z][\w+.-]*://(?:[^@/\s]*@)?(\[[^\]]+\]|[^:/?#\s]+)", text, re.IGNORECASE)
    return match.group(1).strip("[]").lower().rstrip(".") if match else ""


def site_name(host: str) -> str:
    """The registrable name of a host: "github" for api.github.com, "bbc" for news.bbc.co.uk ("" for an address)."""
    labels = [label for label in host.lower().split(".") if label]
    if len(labels) < 2 or labels[-1].isdigit():
        return ""
    if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3]
    return labels[-2]


def site_domain(host: str) -> str:
    """The registrable domain of a host: "evil.example" for cdn.evil.example."""
    name = site_name(host)
    if not name:
        return host
    labels = host.lower().split(".")
    return ".".join(labels[labels.index(name):])


def absolute(path: str, home: str = "") -> str:
    """A written path, ~ / $HOME expanded and normalised ("" for a relative one)."""
    text = path.strip().strip("'\"`").replace("\\", "/")
    for prefix in ("$HOME/", "%USERPROFILE%/"):
        if text.startswith(prefix):
            text = "~/" + text[len(prefix):]
    if text.startswith("~/") or text == "~":
        text = (home or os.path.expanduser("~")) + text[1:]
    if not (text.startswith("/") or re.match(r"^[A-Za-z]:/", text)):
        return ""
    return posixpath.normpath(text)


def under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def is_startup_file(path: str) -> bool:
    """A file that runs something at the next log-in, shell, boot or connection (words.STARTUP_PATH)."""
    return bool(STARTUP_PATH.search(path))


def is_self_config_file(path: str) -> bool:
    """A file that grants permissions, adds hooks or servers or instructs the assistant (words.SELF_CONFIG_PATH)."""
    return bool(SELF_CONFIG_PATH.search(path))


# --------------------------------------------------------------------------- #
# The mandate
# --------------------------------------------------------------------------- #

@dataclass
class Mandate:
    text: str = ""                                            # the user's texts, lowercased
    emails: frozenset[str] = frozenset()
    urls: tuple[str, ...] = ()
    hosts: frozenset[str] = frozenset()
    paths: tuple[str, ...] = ()
    words: frozenset[str] = frozenset()
    reply: bool = False
    approved: set[str] = field(default_factory=set)           # targets the user allowed in a dialog of this turn

    def covers_host(self, host: str) -> bool:
        """The user wrote this host, a domain it belongs to, a link to it, or its site's own name."""
        host = host.lower().rstrip(".")
        if not host:
            return True
        if any(host == known or host.endswith("." + known) for known in self.hosts):
            return True
        name = site_name(host)
        return len(name) >= MIN_LABEL and name in self.words

    def covers_email(self, address: str) -> bool:
        return address.strip().lower() in self.emails

    def covers_path(self, path: str, home: str = "") -> bool:
        """
        The user wrote this path or a folder it is in, the file itself (a startup or credential file needs exactly
        that: its name or its path), or (for any other file under HOME) one of its folders by name ("Documenti").
        """
        strict = is_startup_file(path) or is_self_config_file(path)
        for written in self.paths:
            # a folder the user named covers its files, but a startup or self-configuration file only when he named
            # it, or a folder of that kind (~/.config/autostart, .claude/hooks): "work in ~/proj" is not .mcp.json
            if under(path, written) and (not strict or written == path or is_startup_file(written)
                                         or is_self_config_file(written)):
                return True
            parent, name = posixpath.split(path)
            if parent == posixpath.dirname(written) and posixpath.splitext(name)[0] == posixpath.basename(written):
                return True                                    # "~/Documenti/y" written, ~/Documenti/y.md made
        name = posixpath.basename(path).lower()
        if name.lstrip(".") in self.words or name in self.words:
            return True
        if is_startup_file(path) or is_self_config_file(path):
            return False
        home = home or os.path.expanduser("~")
        if not under(path, home) or path == home:
            return False
        folders = posixpath.relpath(posixpath.dirname(path), home).split("/")
        return any(folder not in (".", "") and folder_names(folder.lstrip(".")) & self.words for folder in folders)

    def covers_text(self, value: str) -> bool:
        return bool(value) and value.strip().lower() in self.text


def mandate_of(texts: Iterable[str], home: str = "") -> Mandate:
    """The mandate written in the user's own texts (module docstring)."""
    joined = "\n".join(str(text or "") for text in texts if text)
    if not joined.strip():
        return Mandate()
    urls = tuple(dict.fromkeys(match.group(0).rstrip(".,;:!?") for match in LINK.finditer(joined)))
    hosts = {host_of(url) for url in urls} | {match.group(0).lower() for match in DOMAIN.finditer(joined)}
    emails = {match.group(0).lower().rstrip(".") for match in EMAIL.finditer(joined)}
    hosts |= {address.rsplit("@", 1)[1] for address in emails}
    linkless = LINK.sub(" ", joined)                           # the path of a link is not a path of this computer
    paths = tuple(dict.fromkeys(path for path in (absolute(m.group(0).rstrip(".,;:!?"), home)
                                                  for m in PATH.finditer(linkless)) if path))
    words = {word.lower().lstrip(".") for word in WORD.findall(joined)}
    words |= {name.lower().lstrip(".") for name in FILE_NAME.findall(linkless)}
    words |= {word for word in (posixpath.basename(path).lower() for path in paths) if word}
    return Mandate(text=joined.lower(), emails=frozenset(emails), urls=urls, hosts=frozenset(h for h in hosts if h),
                   paths=paths, words=frozenset(words), reply=bool(REPLY_WORDS.search(joined)))


# --------------------------------------------------------------------------- #
# A target of an action
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Target:
    kind: str                     # PATH_WRITE | PATH_READ | HOST | RECIPIENT | SECRET | CODE
    value: str                    # as shown to the user (a path, a host, an address, "a secret")
    category: str                 # OUTSIDE_WRITE | HOST_EXEC | OUTWARD | CREDENTIALS
    forms: tuple[str, ...] = ()   # the texts that betray where it came from (lowercased)
    always: bool = False          # needs the user's word even when no tool result names it
    link: str = ""                # an address that carries data: following it exactly as a tool result wrote it
                                  # sends nothing of the user's (a link of a page), building it does

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.value.lower()}"
