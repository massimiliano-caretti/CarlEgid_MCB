"""
Which sites CarlEgid may use in the user's own browser (the browser tool, target "user_browser").

The user's browser holds their sign-ins, so on top of the agent's address rules (safety.UrlPolicy: blocked / allowed
domains, private network) it has its own per-site lists and denied categories:

  user_browser_blocked_sites       never used (subdomains included); always wins
  user_browser_allowed_sites       always usable, also when the site is in a denied category (the owner's choice; the
                                   confirmations before submitting, logging in or paying still apply)
  user_browser_blocked_categories  categories of sites refused by default: "banking" (banks, payment services, brokers,
                                   crypto exchanges), recognised from the site's name (data below)

CarlEgid's own pages and this computer's local services are never used there, whatever the settings: the agent must
never reach its own interface (permission dialogs) with the user's session.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from engine.integrations.browser.safety import domain_matches

# --------------------------------------------------------------------------- #
# Categories (data): a site's host name matched on its labels
# --------------------------------------------------------------------------- #

CATEGORY_HOSTS: dict[str, re.Pattern] = {
    "banking": re.compile(
        r"(^|[.-])(\w*bank\w*|banca\w*|banco\w*|banque\w*|bancaria|bankia|sparkasse\w*|volksbank\w*|raiffeisen\w*|"
        r"creditunion|credit-agricole|creditmutuel|caixa\w*|santander|bbva|ing|unicredit|intesasanpaolo|fineco\w*|"
        r"mediolanum|bancoposta|poste|postepay|hsbc|barclays|natwest|lloyds|chase|wellsfargo|citi(bank)?|"
        r"schwab|fidelity|vanguard|etrade|robinhood|degiro|trading212|revolut|n26|wise|monzo|paypal|satispay|"
        r"venmo|zelle|klarna|stripe|coinbase|binance|kraken|bitpanda|bitstamp)([.-]|$)", re.IGNORECASE),
}
CATEGORY_LABELS = {"banking": "banking and payments"}
LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _local(host: str) -> bool:
    if host in LOCAL_NAMES or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified or address.is_link_local


class UserSitePolicy:
    def __init__(self, allowed: list[str] | None = None, blocked: list[str] | None = None,
                 categories: list[str] | None = None, own_hosts: list[str] | None = None):
        self.allowed = [d for d in allowed or [] if isinstance(d, str) and d.strip()]
        self.blocked = [d for d in blocked or [] if isinstance(d, str) and d.strip()]
        self.categories = [c for c in categories or [] if c in CATEGORY_HOSTS]
        self.own_hosts = {h.lower() for h in own_hosts or [] if h}

    @classmethod
    def from_settings(cls, settings) -> "UserSitePolicy":
        config = getattr(settings, "browser_agent", None)
        server = getattr(settings, "server", None)
        own = [str(getattr(server, "engine_host", "") or "")] if server is not None else []
        return cls(getattr(config, "user_browser_allowed_sites", None), getattr(config, "user_browser_blocked_sites", None),
                   getattr(config, "user_browser_blocked_categories", ["banking"]), own)

    def category_of(self, host: str) -> str | None:
        return next((name for name in self.categories if CATEGORY_HOSTS[name].search(host)), None)

    def problem(self, url: str) -> str | None:
        """Why CarlEgid may not use this address in the user's browser (None = allowed)."""
        try:
            parts = urlsplit(url or "")
        except ValueError:
            return "not a valid web address"
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme not in ("http", "https") or not host:
            return "only web pages (http/https) of your browser are used"
        if _local(host) or host in self.own_hosts:
            return "CarlEgid never uses its own pages or this computer's local services in your browser"
        if any(domain_matches(host, pattern) for pattern in self.blocked):
            return f"{host} is in the blocked sites of your browser (browser_agent.user_browser_blocked_sites)"
        if any(domain_matches(host, pattern) for pattern in self.allowed):
            return None
        category = self.category_of(host)
        if category:
            return (f"{host} looks like a {CATEGORY_LABELS.get(category, category)} site, refused by default in your "
                    "browser (the owner can allow it: browser_agent.user_browser_allowed_sites)")
        return None
