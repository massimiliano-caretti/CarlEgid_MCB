"""
PubChem PUG REST / PUG View (public, anonymous; the tool declares the online use first: online.ensure_online):
compound properties and identifiers by name, SMILES, InChIKey or CID, and the GHS classification (pictograms,
signal word, H and P statements) as PubChem aggregates it from its sources. Bounded answers and time; the client is
injectable for the tests. Nothing about the user is sent besides the identifier asked for.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

BASE = "https://pubchem.ncbi.nlm.nih.gov/rest"
PROPERTIES = ("MolecularFormula,MolecularWeight,ExactMass,IUPACName,CanonicalSMILES,IsomericSMILES,InChI,InChIKey,"
              "XLogP,TPSA,HBondDonorCount,HBondAcceptorCount,Charge")
NAMESPACES = {"name", "smiles", "inchikey", "cid", "formula"}
TIMEOUT_S = 20.0
MAX_BYTES = 4 * 1024 * 1024


class PubChemError(RuntimeError):
    """PubChem did not answer usefully (the message says why)."""


async def _get_json(url: str, client: Any = None) -> dict:
    import httpx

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


async def properties(identifier: str, namespace: str = "name", client: Any = None) -> dict:
    if namespace not in NAMESPACES:
        raise PubChemError(f"namespace: one of {', '.join(sorted(NAMESPACES))}")
    value = quote(str(identifier).strip(), safe="")
    if namespace == "formula":
        url = f"{BASE}/pug/compound/fastformula/{value}/property/{PROPERTIES}/JSON?MaxRecords=10"
    else:
        url = f"{BASE}/pug/compound/{namespace}/{value}/property/{PROPERTIES}/JSON"
    data = await _get_json(url, client)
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


async def ghs(cid: int, client: Any = None) -> dict:
    url = f"{BASE}/pug_view/data/compound/{int(cid)}/JSON?heading=GHS%20Classification"
    data = await _get_json(url, client)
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
