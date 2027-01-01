"""
The security headers of the interface's pages (serve_interface.py): the same for every file, and the script policy of
each HTML page (page_policy), which names the page's own inline scripts by their SHA-256.
"""

from __future__ import annotations

import base64
import hashlib
import re

# Sent with every file: no MIME sniffing, and no other site may show the interface in a frame (a page on the network
# could otherwise lay an invisible CarlEgid over its own buttons and make the user click "Allow" in a permission
# dialog). The IDE plugins open the interface as a top-level page, never in a frame.
# The policy of every page (security review gap #3, 2026-11-28): scripts only from this server, plus the exact inline
# scripts of the page by their SHA-256 (page_policy), no plugins, no <base> or form to another place, never framed.
# An injected <script> or an inline handler never runs, even if markup got past DOMPurify. The other directives (the
# engine's address, frames of the artifacts and the avatar, images) stay open: they vary with the address in use.
BASE_POLICY = "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": f"script-src 'self'; {BASE_POLICY}",
    "Referrer-Policy": "same-origin",
}
INLINE_SCRIPT = re.compile(rb"<script(?P<attributes>[^>]*)>(?P<code>.*?)</script>", re.DOTALL | re.IGNORECASE)
_PAGE_POLICIES: dict[str, str] = {}


def page_policy(body: bytes, etag: str = "") -> str:
    """The Content-Security-Policy of an HTML page: script-src 'self' and the hash of each inline script it holds."""
    if etag and etag in _PAGE_POLICIES:
        return _PAGE_POLICIES[etag]
    hashes = []
    for match in INLINE_SCRIPT.finditer(body):
        attributes = match.group("attributes").lower()
        if b"src=" in attributes or (b"type=" in attributes and b"javascript" not in attributes
                                      and b"module" not in attributes):
            continue                                    # an external file, or data (application/json) never run
        digest = base64.b64encode(hashlib.sha256(match.group("code")).digest()).decode()
        hashes.append(f"'sha256-{digest}'")
    policy = f"script-src 'self'{''.join(' ' + h for h in hashes)}; {BASE_POLICY}"
    if etag:
        _PAGE_POLICIES[etag] = policy
    return policy


__all__ = ["BASE_POLICY", "SECURITY_HEADERS", "page_policy"]
