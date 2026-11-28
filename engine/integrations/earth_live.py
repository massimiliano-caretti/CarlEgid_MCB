"""
Live data of the "Earth from orbit" wallpaper (interface/js/components/earth_wallpaper.js; the owner, 2026-11-27:
"the most truthful possible, a real orbit, day and night"). Off with interface.earth_live: false (then the wallpaper
flies its own orbit over Italy and draws its own clouds). Only the engine goes to the Internet, never the browser.

  iss_elements(settings)   the ISS's latest two-line elements (NORAD 25544: Celestrak, else its mirror), cached
                           TLE_MAX_AGE_S; on a
                           failed refresh the last ones kept (stale) -> {"line1", "line2", "fetched_at", "stale"}
  clouds_file(settings)    today's clouds and snow as a PNG (CLOUD_WIDTH x CLOUD_WIDTH/2, plate carree): the day's
                           true-colour mosaics of five satellites (NASA GIBS: VIIRS on NOAA-21, NOAA-20, Suomi NPP,
                           MODIS on Aqua and Terra), the day before's where today's did not pass yet, merged, compared with the cloud-free Blue Marble of the wallpaper
                           (interface/assets/earth/earth_day.jpg): what is whiter and greyer than the ground is cloud or
                           snow. Red = how much cloud / snow, green = the satellites saw that place today (0 = no data:
                           the wallpaper draws its own clouds there). One file a day, the previous one removed.

Both are public data (NASA imagery is in the public domain; Celestrak's elements are free to use) and nothing about the
user leaves the computer beyond the requests themselves.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.core.platform.http_client import ONLINE, make_client, retry_safe

logger = logging.getLogger(__name__)

TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=TLE"
TLE_BACKUP_URL = "https://tle.ivanstanojevic.me/api/tle/25544"     # the same NORAD elements, as JSON
TLE_MAX_AGE_S = 6 * 3600
GIBS_URL = "https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi"
SATELLITES = ("VIIRS_NOAA21_CorrectedReflectance_TrueColor", "VIIRS_NOAA20_CorrectedReflectance_TrueColor",
              "VIIRS_SNPP_CorrectedReflectance_TrueColor", "MODIS_Aqua_CorrectedReflectance_TrueColor",
              "MODIS_Terra_CorrectedReflectance_TrueColor")
CLOUD_WIDTH = 4096                # about 10 km a pixel: sharp enough seen from 420 km
READY_HOUR_UTC = 6               # before this hour the day's mosaics are thin: yesterday's are used
BASE_MAP = Path(__file__).resolve().parents[2] / "interface" / "assets" / "earth" / "earth_day.jpg"
_lock = asyncio.Lock()


class EarthDataError(RuntimeError):
    """The live data could not be fetched and none is kept."""


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "interface", None), "earth_live", True))


def cache_dir(settings: Any) -> Path:
    folder = Path(settings.paths.data_dir) / "cache" / "earth"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --------------------------------------------------------------------------- #
# The ISS's elements
# --------------------------------------------------------------------------- #

def parse_tle(text: str) -> tuple[str, str]:
    """The two element lines of the ISS in a Celestrak answer (its name line, then lines 1 and 2)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    first = next((line for line in lines if line.startswith("1 25544")), None)
    second = next((line for line in lines if line.startswith("2 25544")), None)
    if not first or not second or len(first) < 69 or len(second) < 69:
        raise EarthDataError("Celestrak's answer holds no ISS elements")
    return first[:69], second[:69]


async def _fetch_elements() -> tuple[str, str]:
    """Celestrak first; its mirror when Celestrak refuses (it limits repeated downloads of the same elements)."""
    async with make_client(ONLINE, pinned=True, headers={"User-Agent": "CarlEgid-earth-wallpaper"}) as client:
        try:
            answer = await retry_safe(lambda: client.get(TLE_URL), method="GET")
            answer.raise_for_status()
            return parse_tle(answer.text)
        except Exception as exc:  # noqa: BLE001 - refused or down: the mirror
            logger.info("Celestrak did not give the ISS elements (%s): the mirror is asked", exc)
        answer = await retry_safe(lambda: client.get(TLE_BACKUP_URL), method="GET")
        answer.raise_for_status()
        found = answer.json()
        return parse_tle(f"{found.get('line1', '')}\n{found.get('line2', '')}")


async def iss_elements(settings: Any, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    saved = cache_dir(settings) / "iss.tle"
    kept = None
    if saved.is_file():
        kept = saved.read_text(encoding="utf-8").splitlines()
        if now - saved.stat().st_mtime < TLE_MAX_AGE_S and len(kept) >= 2:
            return {"line1": kept[0], "line2": kept[1], "fetched_at": saved.stat().st_mtime, "stale": False}
    try:
        first, second = await _fetch_elements()
    except Exception as exc:  # noqa: BLE001 - offline, refused, changed: the last elements kept, else the error
        if kept and len(kept) >= 2:
            logger.info("ISS elements not refreshed (%s): the kept ones are used", exc)
            return {"line1": kept[0], "line2": kept[1], "fetched_at": saved.stat().st_mtime, "stale": True}
        raise EarthDataError(f"ISS elements not available: {exc}") from exc
    saved.write_text(f"{first}\n{second}\n", encoding="utf-8")
    return {"line1": first, "line2": second, "fetched_at": time.time(), "stale": False}


# --------------------------------------------------------------------------- #
# Today's clouds and snow
# --------------------------------------------------------------------------- #

def mosaic_day(now: datetime | None = None) -> str:
    """The day whose mosaics are used (UTC): today once READY_HOUR_UTC has passed, else yesterday."""
    now = now or datetime.now(timezone.utc)
    day = now.date() if now.hour >= READY_HOUR_UTC else now.date() - timedelta(days=1)
    return day.isoformat()


def layer_url(layer: str, day: str, width: int = CLOUD_WIDTH) -> str:
    return (f"{GIBS_URL}?SERVICE=WMS&REQUEST=GetMap&VERSION=1.3.0&LAYERS={layer}&STYLES=&CRS=EPSG:4326"
            f"&BBOX=-90,-180,90,180&WIDTH={width}&HEIGHT={width // 2}&FORMAT=image/jpeg&TIME={day}")   # no data = black


def cloud_map(mosaics: list[bytes], base: Path = BASE_MAP, width: int = CLOUD_WIDTH) -> bytes:
    """The PNG of red = cloud or snow, green = seen today, from the satellites' mosaics (first one that saw wins)."""
    import numpy as np
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = None
    size = (width, width // 2)
    seen = np.zeros(size[::-1], dtype=bool)
    today = np.zeros((*size[::-1], 3), dtype=np.float32)
    for raw in mosaics:
        layer = np.asarray(Image.open(io.BytesIO(raw)).convert("RGBA").resize(size, Image.BILINEAR), dtype=np.float32) / 255
        has = (layer[..., 3] > 0.5) & (layer[..., :3].max(axis=-1) > 0.03) & ~seen       # black: no pass there
        today[has] = layer[..., :3][has]
        seen |= has
    ground = np.asarray(Image.open(base).convert("RGB").resize(size, Image.BILINEAR), dtype=np.float32) / 255
    light = lambda image: 0.2126 * image[..., 0] + 0.7152 * image[..., 1] + 0.0722 * image[..., 2]  # noqa: E731
    brighter = np.clip((light(today) - light(ground)) / np.maximum(1 - light(ground), 0.05), 0, 1)
    top, bottom = today.max(axis=-1), today.min(axis=-1)
    grey = np.clip(1 - ((top - bottom) / np.maximum(top, 1e-3) - 0.12) / 0.25, 0, 1)    # clouds and snow are grey-white
    cover = np.clip((brighter - 0.16) / 0.58, 0, 1) * grey * seen        # the sun's glint on the sea stays below
    picture = np.zeros((*size[::-1], 3), dtype=np.uint8)
    picture[..., 0] = (cover * 255).astype(np.uint8)
    picture[..., 1] = (seen * 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(picture, "RGB").save(out, format="PNG", optimize=True)
    return out.getvalue()


async def clouds_file(settings: Any, now: datetime | None = None) -> Path:
    day = mosaic_day(now)
    folder = cache_dir(settings)
    target = folder / f"clouds-{day}.png"
    if target.is_file():
        return target
    async with _lock:
        if target.is_file():
            return target
        mosaics: list[bytes] = []
        before = (datetime.fromisoformat(day) - timedelta(days=1)).date().isoformat()
        async with make_client(ONLINE, pinned=True, headers={"User-Agent": "CarlEgid-earth-wallpaper"}) as client:
            # the day's five mosaics first, then the day before's where none of them passed yet (the other side of
            # the planet, still in its day): one place takes the first mosaic that saw it
            for when, layer in [(when, layer) for when in (day, before) for layer in SATELLITES]:
                try:
                    answer = await retry_safe(lambda layer=layer, when=when: client.get(layer_url(layer, when)),
                                              method="GET")
                    if answer.status_code == 200 and answer.headers.get("content-type", "").startswith("image/"):
                        mosaics.append(answer.content)
                except Exception as exc:  # noqa: BLE001 - one satellite missing: the others still make the map
                    logger.info("GIBS %s for %s not fetched: %s", layer, when, exc)
        if not mosaics:
            kept = sorted(folder.glob("clouds-*.png"))
            if kept:
                return kept[-1]                       # offline: the last day kept
            raise EarthDataError("no satellite mosaic could be fetched")
        data = await asyncio.to_thread(cloud_map, mosaics)
        partial = target.with_suffix(".partial")
        partial.write_bytes(data)
        partial.replace(target)
        for old in folder.glob("clouds-*.png"):
            if old != target:
                old.unlink(missing_ok=True)
        return target


__all__ = ["EarthDataError", "SATELLITES", "cloud_map", "clouds_file", "enabled", "iss_elements", "layer_url",
           "mosaic_day", "parse_tle"]
