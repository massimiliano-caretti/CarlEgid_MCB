"""
AcoustID lookup (online, only after the user's OK: engine/domains/framework/online.py): a Chromaprint fingerprint
(never the audio) and the duration are sent; the answer lists the MusicBrainz recordings that match, with a score.

The application key is the user's own free AcoustID key (https://acoustid.org/new-application), kept by
engine/integrations/channels/base.py SecretStore (env CARLEGID_ACOUSTID_KEY or data/secrets/acoustid_key): never in
settings.yaml, a prompt or a log.
"""

from __future__ import annotations

from typing import Any

from engine.domains.arts.music import MusicError

LOOKUP_URL = "https://api.acoustid.org/v2/lookup"
SECRET_FILE = "acoustid_key"
SECRET_ENV = "CARLEGID_ACOUSTID_KEY"
TIMEOUT_S = 20.0


def matches(data: dict, limit: int = 5) -> list[dict]:
    """The recordings of an AcoustID answer, best score first."""
    if data.get("status") != "ok":
        message = (data.get("error") or {}).get("message") or "unknown error"
        raise MusicError(f"AcoustID answered with an error: {message}")
    rows = []
    for result in data.get("results") or []:
        score = float(result.get("score") or 0.0)
        for recording in result.get("recordings") or []:
            artists = ", ".join(a.get("name", "") for a in recording.get("artists") or [] if a.get("name"))
            groups = [g.get("title", "") for g in recording.get("releasegroups") or [] if g.get("title")]
            rows.append({"score": round(score, 3), "title": recording.get("title", ""), "artists": artists,
                         "releases": groups[:3], "musicbrainz_recording": recording.get("id", ""),
                         "link": f"https://musicbrainz.org/recording/{recording.get('id')}" if recording.get("id")
                         else ""})
    rows.sort(key=lambda row: -row["score"])
    return rows[:limit]


async def lookup(key: str, fingerprint: str, duration: float, client: Any = None) -> dict:
    """The raw JSON answer of AcoustID (httpx; a client can be given by tests)."""
    import httpx

    params = {"client": key, "meta": "recordings releasegroups", "duration": str(int(round(duration))),
              "fingerprint": fingerprint, "format": "json"}
    owned = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S)
    try:
        response = await client.post(LOOKUP_URL, data=params)
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MusicError(f"AcoustID not reached: {exc}") from exc
    finally:
        if owned:
            await client.aclose()
