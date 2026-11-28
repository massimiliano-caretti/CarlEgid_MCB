"""
The offline guard of the fresh-installation child process (standard library only): a new installation on a machine
without the internet. A connection to anything but loopback, and a lookup of any name but localhost, is refused (the
code sees "unreachable", as offline) and recorded, so the check can report what a first start tried to reach.
"""

from __future__ import annotations

import ipaddress
import socket

ATTEMPTS: list[str] = []
_ORIGINAL: dict = {}
LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", ""}


def _loopback(host) -> bool:
    text = (host.decode() if isinstance(host, bytes) else str(host or "")).strip("[]").split("%")[0].lower()
    if text in LOCAL_NAMES or text == socket.gethostname().lower():
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def _numeric(host) -> bool:
    try:
        ipaddress.ip_address(str(host).strip("[]").split("%")[0])
        return True
    except ValueError:
        return False


def _refuse(what: str):
    ATTEMPTS.append(what)
    return ConnectionRefusedError(f"offline (fresh-installation check): {what}")


def install() -> None:
    if _ORIGINAL:
        return
    _ORIGINAL.update(connect=socket.socket.connect, connect_ex=socket.socket.connect_ex,
                     getaddrinfo=socket.getaddrinfo)

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address[0]):
            raise _refuse(f"connect {address[0]}:{address[1]}")
        return _ORIGINAL["connect"](self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _loopback(address[0]):
            _refuse(f"connect {address[0]}:{address[1]}")
            return 111
        return _ORIGINAL["connect_ex"](self, address)

    def getaddrinfo(host, port, *args, **kwargs):
        if host is not None and not _numeric(host) and not _loopback(host):
            ATTEMPTS.append(f"lookup {host}")
            raise socket.gaierror(socket.EAI_NONAME, f"offline (fresh-installation check): {host}")
        return _ORIGINAL["getaddrinfo"](host, port, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, getaddrinfo
