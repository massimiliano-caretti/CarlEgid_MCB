"""
What never leaves the computer in a web search query (live 2026-12-14: the model, without a file tool, searched the
web for "list files in folder /home/<user>/.../data/CARLEGID_SYSTEM/media/files/<chat id>", sending the user's
name and the layout of their disk to a public search engine).

    local_path(query)   the first local path found in the query ("" when none): home and user folders, network
                        shares, file:// links and CarlEgid's own data folder (system paths such as /etc/nginx name
                        no one and stay searchable)
    REFUSED             the tool result given instead (model-facing)
"""

from __future__ import annotations

import re

LOCAL = re.compile(
    r"(?:^|[\s\"'(=:])(?:~/|/home/|/Users/|/root/|[A-Za-z]:\\Users\\|\\\\[\w.-]+\\)\S*"
    r"|file://\S+|\bCARLEGID_SYSTEM\b\S*",
    re.IGNORECASE,
)

REFUSED = ("Not searched: the query holds a path of this computer ({path}), and nothing of the user's disk is ever "
           "sent to a search engine. Search with words only; a local file is not on the web.")


def local_path(query: str) -> str:
    """The first local path in the query, "" when there is none."""
    found = LOCAL.search(str(query or ""))
    return found.group(0).strip(" \"'(=:") if found else ""


__all__ = ["LOCAL", "REFUSED", "local_path"]
