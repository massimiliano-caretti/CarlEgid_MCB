"""
PubChem PUG REST / PUG View (public, anonymous; the tool declares the online use first: online.ensure_online):
compound properties and identifiers by name, SMILES, InChIKey or CID, and the GHS classification (pictograms,
signal word, H and P statements) as PubChem aggregates it from its sources. Nothing about the user is sent besides
the identifier asked for.

Every request goes through the HTTP layer of the scientific databases
(engine/integrations/science_databases/client.Session) when the caller passes a session: the outbound policy of
fetch_webpage, the bounded size, and above all the rate limit shared by every chat of this engine (PubChem allows
no more than 5 requests/s per address; science_db.rate_limits overrides it). Without a session the bare client is
used, and it waits on the same limiter.

Identical answers are kept for CACHE_SECONDS, so a loop over the same compounds (properties then safety, or a table
of molecules) does not ask PubChem twice for the same URL. Only answers are cached, never failures.
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

BASE = "https://pubchem.ncbi.nlm.nih.gov/rest"
PROPERTIES = ("MolecularFormula,MolecularWeight,ExactMass,IUPACName,CanonicalSMILES,IsomericSMILES,InChI,InChIKey,"
              "XLogP,TPSA,HBondDonorCount,HBondAcceptorCount,Charge")
NAMESPACES = {"name", "smiles", "inchikey", "cid", "formula"}
TIMEOUT_S = 20.0
MAX_BYTES = 4 * 1024 * 1024
SERVICE = "pubchem"                      # the key of the rate limit (client.DEFAULT_RATES, science_db.rate_limits)
CACHE_SECONDS = 600.0
CACHE_MAX = 128                          # oldest entries dropped first; the answers are small JSON objects

_CACHE: dict[str, tuple[float, dict]] = {}


class PubChemError(RuntimeError):
    """PubChem did not answer usefully (the message says why)."""


def clear_cache() -> None:
    _CACHE.clear()


def _cached(url: str, now: float) -> dict | None:
    entry = _CACHE.get(url)
    if entry is None:
        return None
    stored, data = entry
    if now - stored > CACHE_SECONDS:
        _CACHE.pop(url, None)
        return None
    return data


def _keep(url: str, data: dict, now: float) -> None:
    for old in [u for u, (stored, _) in _CACHE.items() if now - stored > CACHE_SECONDS]:
        _CACHE.pop(old, None)
    while len(_CACHE) >= CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)), None)
    _CACHE[url] = (now, data)


async def _through_session(url: str, session: Any) -> dict:
    """The science-databases session: rate limit, size gate, outbound policy. Nothing is saved to disk."""
    from engine.integrations.science_databases.client import ScienceDbError

    try:
        answer = await session.get(SERVICE, url, accept_status=(404,))
    except ScienceDbError as exc:
        raise PubChemError(str(exc)) from exc
    if answer.status == 404:
        raise PubChemError("PubChem has no compound with this identifier")
    try:
        return answer.json_object()
    except ScienceDbError as exc:
        raise PubChemError(str(exc)) from exc


async def _through_client(url: str, client: Any) -> dict:
    """Without a session (tests, callers outside a tool call): the same shared limiter, then one bare request."""
    import httpx

    from engine.integrations.science_databases.client import LIMITER, rate_for

    await LIMITER.wait(SERVICE, rate_for(SERVICE))
    owned = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=True,
                                         headers={"User-Agent": "CarlEgid/1.0 (local assistant; chemistry)"})
    try:
        response = await client.get(url)
        if response.status_code == 404:
            raise PubChemError("PubChem has no compound with this identifier")
        if response.status_code >= 400:
            raise PubChemError(f"PubChem answered HTTP {response.status_code}")
        if len(response.content) > MAX_BYTES:
            raise PubChemError("PubChem's answer is too large")
        return response.json()
    finally:
        if owned:
            await client.aclose()


async def _get_json(url: str, client: Any = None, session: Any = None) -> dict:
    now = time.monotonic()
    kept = _cached(url, now)
    if kept is not None:
        return kept
    data = await (_through_session(url, session) if session is not None else _through_client(url, client))
    if isinstance(data, dict):
        _keep(url, data, now)
    return data


async def properties(identifier: str, namespace: str = "name", client: Any = None, session: Any = None) -> dict:
    if namespace not in NAMESPACES:
        raise PubChemError(f"namespace: one of {', '.join(sorted(NAMESPACES))}")
    value = quote(str(identifier).strip(), safe="")
    if namespace == "formula":
        url = f"{BASE}/pug/compound/fastformula/{value}/property/{PROPERTIES}/JSON?MaxRecords=10"
    else:
        url = f"{BASE}/pug/compound/{namespace}/{value}/property/{PROPERTIES}/JSON"
    data = await _get_json(url, client, session)
    rows = (data.get("PropertyTable") or {}).get("Properties") or []
    if not rows:
        raise PubChemError("PubChem returned no properties")
    for row in rows:
        row["url"] = f"https://pubchem.ncbi.nlm.nih.gov/compound/{row.get('CID')}"
    return {"query": identifier, "namespace": namespace, "compounds": rows[:10], "source": "PubChem (NCBI)"}


def _strings(node: Any) -> list[str]:
    value = (node or {}).get("Value") or {}
    texts = []
    for item in value.get("StringWithMarkup") or []:
        if item.get("String"):
            texts.append(item["String"])
        for markup in item.get("Markup") or []:
            if markup.get("Type") == "Icon" and markup.get("Extra"):
                texts.append(f"[pictogram] {markup['Extra']}")
    return texts


def _walk(node: Any, found: dict[str, list[str]]) -> None:
    if isinstance(node, dict):
        for info in node.get("Information") or []:
            name = str(info.get("Name") or "")
            found.setdefault(name, [])
            for text in _strings(info):
                if text not in found[name]:
                    found[name].append(text)
        for child in node.get("Section") or []:
            _walk(child, found)
        if "Record" in node:
            _walk(node["Record"], found)


async def ghs(cid: int, client: Any = None, session: Any = None) -> dict:
    url = f"{BASE}/pug_view/data/compound/{int(cid)}/JSON?heading=GHS%20Classification"
    data = await _get_json(url, client, session)
    found: dict[str, list[str]] = {}
    _walk(data, found)
    pictograms = [t.replace("[pictogram] ", "") for t in found.get("Pictogram(s)", []) if t.startswith("[pictogram]")]
    hazards = found.get("GHS Hazard Statements", [])
    if not (pictograms or hazards or found.get("Signal")):
        raise PubChemError("PubChem has no GHS classification for this compound")
    return {"cid": int(cid), "pictograms": pictograms, "signal_word": found.get("Signal", []),
            "hazard_statements": hazards[:40], "precautionary_codes": found.get("Precautionary Statement Codes", [])[:10],
            "url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{int(cid)}#section=Safety-and-Hazards",
            "notes": ["aggregated from the notifications of PubChem's sources (ECHA C&L inventory and others): the "
                      "supplier's SDS for the product in hand prevails"]}
