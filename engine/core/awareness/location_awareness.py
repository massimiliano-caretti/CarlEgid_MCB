"""
Space orientation of CarlEgid: where the computer (approximately) is.

Combines several clues, all obtained from the local machine or from public services:
  - geolocation of the public IP from several services (for comparison)
  - time zone and language of the system (consistency check)
  - active network and visible Wi-Fi networks (hotspot names often reveal the place)

The summary is cached and inserted in the system prompt.
With `location.lookup: off` no automatic request reaches the IP services (start-up warm-up and hourly background
refresh): the prompt keeps the local clues only. The explicit locate_me tool (force=True) still asks them.
"""

from __future__ import annotations

import asyncio
import collections
import dataclasses
import json
import locale
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

CACHE_SECONDS = 3600
RETRY_SECONDS = 120                   # a lookup that found no country is tried again this soon, never in an hour
# HTTPS services only (D83: ip-api.com, plain http on its free plan, was removed)
IP_SERVICES = (
    ("ipwho.is", "https://ipwho.is/"),
    ("ipinfo.io", "https://ipinfo.io/json"),
)


@dataclass
class LocationReport:
    city: str = ""
    region: str = ""
    country: str = ""
    latitude: float | None = None
    longitude: float | None = None
    isp: str = ""
    public_ip: str = ""
    sources: list[str] = field(default_factory=list)
    city_agreement: bool = False      # True when at least two sources indicate the same city
    system_timezone: str = ""
    system_locale: str = ""
    active_network: str = ""
    visible_wifi: list[str] = field(default_factory=list)
    remembered_at: float = 0.0        # > 0: the last known place, found then, not yet confirmed since this start

    def short(self) -> str:
        if not self.country:
            return "unknown"
        if self.city_agreement:
            place = ", ".join(p for p in (self.city, self.region, self.country) if p)
            found = f"{place} (estimated from the public IP: the sources agree on the city)"
        else:
            found = (f"{self.country} (country reliable; city UNCERTAIN: the IP sources indicate different places, "
                     f"e.g. {', '.join(s.split(': ')[1] for s in self.sources)})")
        if self.remembered_at:
            return (f"last known: {found}, as of {datetime.fromtimestamp(self.remembered_at):%d/%m/%Y %H:%M}; not yet "
                    "confirmed since this start (the computer travels with its owner: it may have moved)")
        return found

    def detailed(self) -> str:
        coordinates = f"{self.latitude:.3f}, {self.longitude:.3f}" if self.latitude is not None else "n/a"
        lines = [
            f"Estimated position: {self.short()}",
            f"Most likely city: {self.city or 'n/a'} "
            f"({'confirmed by several sources' if self.city_agreement else 'not confirmed'})",
            f"Approximate coordinates: {coordinates}",
            f"Public IP: {self.public_ip or 'n/a'} - provider: {self.isp or 'n/a'}",
            f"Agreeing sources: {', '.join(self.sources) or 'none'}",
            f"System time zone: {self.system_timezone or 'n/a'} - language: {self.system_locale or 'n/a'}",
            f"Active network: {self.active_network or 'n/a'}",
            f"Visible Wi-Fi networks: {', '.join(self.visible_wifi[:15]) or 'none detected'}",
            "Technical clues to interpret: the names of the Wi-Fi networks often contain the provider (which indicates the "
            "country) or the name of a place (hotel, shop, town); the time zone confirms the area.",
            "Note: IP geolocation indicates the position of the provider; with a VPN or a mobile network it can be far "
            "from the real place.",
        ]
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Collecting the clues
# ---------------------------------------------------------------------------

async def _query_ip_service(client: httpx.AsyncClient, name: str, url: str) -> dict | None:
    try:
        data = (await client.get(url)).json()
    except (httpx.HTTPError, ValueError):
        return None
    if name == "ipinfo.io":
        latitude, longitude = (data.get("loc") or ",").split(",") if data.get("loc") else (None, None)
        return {"city": data.get("city"), "region": data.get("region"), "country": data.get("country"),
                "lat": latitude, "lon": longitude, "isp": data.get("org"), "ip": data.get("ip")}
    if name == "ipwho.is" and data.get("success"):
        return {"city": data.get("city"), "region": data.get("region"), "country": data.get("country"),
                "lat": data.get("latitude"), "lon": data.get("longitude"),
                "isp": (data.get("connection") or {}).get("isp"), "ip": data.get("ip")}
    return None


async def _run(*command: str) -> str:
    from engine.core.platform.probes import run_quick
    _, output = await run_quick(list(command), timeout=10)
    return output.strip()


def _system_timezone() -> str:
    """The IANA name from the /etc/localtime link (Linux, macOS), else the abbreviation (Windows, no link)."""
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        target = ""
    if "zoneinfo/" in target.replace(os.sep, "/"):
        return target.replace(os.sep, "/").split("zoneinfo/")[-1]
    return time.tzname[0]


async def collect_location(include_wifi: bool = True) -> LocationReport:
    report = LocationReport(system_timezone=_system_timezone(), system_locale=locale.getlocale()[0] or os.environ.get("LANG", ""))
    async with httpx.AsyncClient(timeout=8) as client:
        answers = await asyncio.gather(*(_query_ip_service(client, n, u) for n, u in IP_SERVICES))
    valid = [(name, answer) for (name, _), answer in zip(IP_SERVICES, answers) if answer and answer.get("city")]
    city_votes = collections.Counter(answer["city"] for _, answer in valid)
    best_city, votes = city_votes.most_common(1)[0] if city_votes else ("", 0)
    report.city_agreement = votes >= 2
    # The "main" source is one of those that indicate the most voted city
    valid.sort(key=lambda item: item[1]["city"] != best_city)
    for name, answer in valid:
        report.sources.append(f"{name}: {answer['city']}")
        if not report.city:
            report.city, report.region, report.country = answer["city"], answer.get("region") or "", answer.get("country") or ""
            report.isp, report.public_ip = answer.get("isp") or "", answer.get("ip") or ""
            try:
                report.latitude, report.longitude = float(answer["lat"]), float(answer["lon"])
            except (TypeError, ValueError):
                pass
    report.active_network = (await _run("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active")).replace("\n", "; ")
    if include_wifi:
        wifi = await _run("nmcli", "-t", "-f", "SSID", "device", "wifi", "list")
        report.visible_wifi = sorted({line for line in wifi.splitlines() if line.strip()})
    return report


_LATEST: list[LocationReport] = []          # the place the running CarlEgid knows now (latest_short)


def latest_short() -> str:
    """The place known now, for a prompt without the services at hand (a specialist, a side question): "" when none."""
    return _LATEST[0].short() if _LATEST and _LATEST[0].country else ""


def _known(report: LocationReport | None) -> LocationReport | None:
    if report is not None and report.country:
        _LATEST[:] = [report]
    return report


class LocationAwareness:
    """
    Cache of the position for the system prompt (refreshed at most every hour).
    The answer never waits for the network: current() returns the cached report at once and,
    when it is old or missing, refreshes it in the background (force=True waits, for the locate_me tool).
    """

    def __init__(self, options=None, store: Path | str | None = None):
        self._options = options                    # LocationSettings (read at each use: a change applies at once)
        self._store = Path(store) if store else None   # the last place found, kept across restarts (data folder)
        self._report: LocationReport | None = _known(self._remembered())
        self._timestamp = 0.0                      # 0: the remembered place is refreshed at the first use
        self._refresh_task: asyncio.Task | None = None

    def _remembered(self) -> LocationReport | None:
        """The last place found before this start (the owner, 2026-11-04: CarlEgid always oriented in space at every
        chat start: a restart said "unknown" until the IP lookup ended), marked as not yet confirmed."""
        if self._store is None or not self._store.is_file():
            return None
        try:
            saved = json.loads(self._store.read_text(encoding="utf-8"))
            names = {item.name for item in dataclasses.fields(LocationReport)}
            report = LocationReport(**{key: value for key, value in saved.get("report", {}).items() if key in names})
            report.remembered_at = float(saved.get("at") or 0.0) or time.time()
            return report if report.country else None
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Last known position not read from %s: %s", self._store, exc)
            return None

    def _remember(self, report: LocationReport) -> None:
        if self._store is None:
            return
        try:
            self._store.parent.mkdir(parents=True, exist_ok=True)
            kept = {**dataclasses.asdict(report), "visible_wifi": [], "remembered_at": 0.0}
            temporary = self._store.with_suffix(".tmp")
            temporary.write_text(json.dumps({"at": time.time(), "report": kept}), encoding="utf-8")
            temporary.replace(self._store)
        except OSError as exc:
            logger.warning("Position not kept in %s: %s", self._store, exc)

    def _is_stale(self) -> bool:
        return not self._report or time.time() - self._timestamp > CACHE_SECONDS

    async def _collect(self, include_wifi: bool) -> LocationReport:
        try:
            found = await collect_location(include_wifi=include_wifi)
        except Exception as exc:
            logger.warning("Position not determined: %s", exc)
            found = None
        if found is not None and found.country:
            self._report, self._timestamp = _known(found), time.time()
            self._remember(found)
        else:                                      # no country found (no network...): the known place stays, and
            self._report = self._report or found or LocationReport(system_timezone=_system_timezone())
            self._timestamp = time.time() - CACHE_SECONDS + RETRY_SECONDS      # the lookup is tried again soon
        return self._report

    @property
    def automatic_lookup(self) -> bool:
        """False with `location.lookup: off`: no automatic request to the IP-geolocation services."""
        return str(getattr(self._options, "lookup", "auto") or "auto").strip().lower() != "off"

    def refresh_in_background(self) -> None:
        """Starts a refresh unless one is already running (never with `location.lookup: off`)."""
        if not self.automatic_lookup:
            return
        if self._refresh_task and not self._refresh_task.done():
            return
        try:
            self._refresh_task = asyncio.get_running_loop().create_task(self._collect(include_wifi=False))
        except RuntimeError:
            pass                                   # no event loop (synchronous use): nothing to schedule

    async def current(self, force: bool = False, include_wifi: bool = False) -> LocationReport:
        if force:
            return await self._collect(include_wifi)
        if self._is_stale():
            self.refresh_in_background()
        # Until the first refresh ends only the local clues are known (time zone, language)
        return self._report or LocationReport(system_timezone=_system_timezone(),
                                              system_locale=locale.getlocale()[0] or os.environ.get("LANG", ""))
