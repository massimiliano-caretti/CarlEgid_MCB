"""
Real time, OFFLINE: the heart rate the watch broadcasts (and speed / cadence / power when the model and its sensors
broadcast them), with zone cues for listeners such as the Presence agent's voice.

Radio channels (optional libraries, only when installed; CarlEgid never installs them):
  Bluetooth LE  `bleak`: the standard Heart Rate service 0x180D, measurement characteristic 0x2A37 (flags byte:
                bit 0 = 16-bit value, bits 1-2 = skin contact, bit 3 = energy expended present, bit 4 = RR intervals
                in 1/1024 s); Running Speed and Cadence 0x2A53 (speed in 1/256 m/s, cadence in steps/min);
                Cycling Power 0x2A63 (instantaneous power, signed 16 bits, after the 16-bit flags). On the watch:
                "Broadcast Heart Rate" (or "Virtual Run" / sensor broadcast on some models).
  ANT+          `openant` with a USB ANT+ stick: the heart-rate device profile (data page byte 7 = computed heart
                rate, bytes 4-5 = beat time in 1/1024 s, byte 6 = beat count).

LiveSession keeps the samples, the zone of each heart rate (analysis.zone_of with the user's zones) and makes CUES:
a zone change is announced once the new zone has held for cue_hold_s and at most every cue_interval_s; the text is
"You're in zone 4 (162 bpm)". Every sample and cue goes to the registered listeners:

    from engine.domains.everyday.garmin import live
    live.add_listener(callback)        # callback(event: dict) — {"type": "sample" | "cue" | "stopped", ...}

The manager (one live session per engine) runs the radio in the background for at most garmin.live_max_minutes and
writes the samples to a CSV in the chat's outputs folder when it stops.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.domains.everyday.garmin.analysis import zone_of
from engine.core.service_views import Presence

logger = logging.getLogger(__name__)

HR_SERVICE = "0000180d-0000-1000-8000-00805f9b34fb"
HR_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"
RSC_MEASUREMENT = "00002a53-0000-1000-8000-00805f9b34fb"
POWER_MEASUREMENT = "00002a63-0000-1000-8000-00805f9b34fb"


# --------------------------------------------------------------------------- #
# Parsing of the broadcasts
# --------------------------------------------------------------------------- #

def parse_hr_measurement(data: bytes) -> dict:
    """The Heart Rate Measurement characteristic (Bluetooth SIG GATT 0x2A37)."""
    data = bytes(data)
    if len(data) < 2:
        raise ValueError("heart-rate measurement too short")
    flags = data[0]
    offset = 1
    if flags & 0x01:
        hr = struct.unpack_from("<H", data, offset)[0]
        offset += 2
    else:
        hr = data[offset]
        offset += 1
    contact = {2: False, 3: True}.get((flags >> 1) & 0x03)          # None = not supported
    energy = None
    if flags & 0x08 and offset + 2 <= len(data):
        energy = struct.unpack_from("<H", data, offset)[0]
        offset += 2
    rr = []
    if flags & 0x10:
        while offset + 2 <= len(data):
            rr.append(round(struct.unpack_from("<H", data, offset)[0] * 1000 / 1024, 1))
            offset += 2
    return {"heart_rate": hr, "contact": contact, "energy_kj": energy, "rr_ms": rr}


def parse_rsc_measurement(data: bytes) -> dict:
    """Running Speed and Cadence measurement (0x2A53): speed m/s, cadence steps/min, optional stride and distance."""
    data = bytes(data)
    flags = data[0]
    speed = struct.unpack_from("<H", data, 1)[0] / 256
    cadence = data[3]
    offset = 4
    stride = distance = None
    if flags & 0x01 and offset + 2 <= len(data):
        stride = struct.unpack_from("<H", data, offset)[0] / 100
        offset += 2
    if flags & 0x02 and offset + 4 <= len(data):
        distance = struct.unpack_from("<I", data, offset)[0] / 10
    return {"speed": speed, "cadence": cadence, "stride_m": stride, "distance_m": distance,
            "running": bool(flags & 0x04)}


def parse_cycling_power(data: bytes) -> dict:
    """Cycling Power measurement (0x2A63): the instantaneous power in W."""
    return {"power": struct.unpack_from("<h", bytes(data), 2)[0]}


def parse_ant_hr_page(page: bytes) -> dict:
    """An ANT+ heart-rate data page (8 bytes)."""
    page = bytes(page)
    if len(page) != 8:
        raise ValueError("an ANT+ data page has 8 bytes")
    return {"page": page[0] & 0x7F, "beat_time_s": struct.unpack_from("<H", page, 4)[0] / 1024,
            "beat_count": page[6], "heart_rate": page[7]}


# --------------------------------------------------------------------------- #
# Listeners (Presence and any other consumer)
# --------------------------------------------------------------------------- #

_listeners: list[Callable[[dict], Any]] = []
_listeners_lock = threading.Lock()


def add_listener(callback: Callable[[dict], Any]) -> None:
    with _listeners_lock:
        if callback not in _listeners:
            _listeners.append(callback)


def remove_listener(callback: Callable[[dict], Any]) -> None:
    with _listeners_lock:
        if callback in _listeners:
            _listeners.remove(callback)


def _publish(event: dict) -> None:
    with _listeners_lock:
        listeners = list(_listeners)
    for callback in listeners:
        try:
            result = callback(event)
            if asyncio.iscoroutine(result):
                asyncio.ensure_future(result)
        except Exception as exc:                                    # a broken listener never stops the session
            logger.warning("Live listener failed: %s", exc)


# --------------------------------------------------------------------------- #
# Session
# --------------------------------------------------------------------------- #

@dataclass
class LiveSession:
    zones: list[tuple[int, float, float]] = field(default_factory=list)
    cue_hold_s: float = 10.0
    cue_interval_s: float = 30.0
    channel: str = ""
    device: str = ""
    started: float = field(default_factory=time.time)
    samples: list[dict] = field(default_factory=list)
    cues: list[str] = field(default_factory=list)
    _zone: int | None = None
    _candidate: int | None = None
    _candidate_since: float = 0.0
    _last_cue: float = -1e9

    def add(self, values: dict, now: float | None = None) -> str:
        """One broadcast (heart_rate, speed, cadence, power...); returns the cue text made by it ("" = none)."""
        now = time.time() if now is None else now
        sample = {"t": now, **{k: v for k, v in values.items() if v is not None and k != "rr_ms"}}
        self.samples.append(sample)
        _publish({"type": "sample", **sample})
        hr = values.get("heart_rate")
        if not hr or not self.zones:
            return ""
        zone = zone_of(float(hr), self.zones)
        if zone != self._candidate:
            self._candidate, self._candidate_since = zone, now
        if (zone != self._zone and now - self._candidate_since >= self.cue_hold_s
                and now - self._last_cue >= self.cue_interval_s):
            self._zone, self._last_cue = zone, now
            text = (f"You're in zone {zone} ({int(hr)} bpm)" if zone else
                    f"Below zone 1 ({int(hr)} bpm)")
            self.cues.append(text)
            _publish({"type": "cue", "text": text, "zone": zone, "heart_rate": hr, "t": now})
            return text
        return ""

    def status(self) -> dict:
        rates = [s["heart_rate"] for s in self.samples if s.get("heart_rate")]
        last = self.samples[-1] if self.samples else {}
        return {"channel": self.channel, "device": self.device, "seconds": round(time.time() - self.started),
                "samples": len(self.samples), "heart_rate": last.get("heart_rate"),
                "zone": zone_of(float(last["heart_rate"]), self.zones) if last.get("heart_rate") and self.zones else None,
                "avg_hr": round(sum(rates) / len(rates), 1) if rates else None, "max_hr": max(rates) if rates else None,
                "speed": last.get("speed"), "cadence": last.get("cadence"), "power": last.get("power"),
                "cues": self.cues[-5:]}

    def write_csv(self, target: Path) -> Path:
        keys = ["t", "heart_rate", "speed", "cadence", "power", "contact"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys, extrasaction="ignore")
            writer.writeheader()
            for sample in self.samples:
                writer.writerow({**sample, "t": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(sample["t"]))})
        return target


# --------------------------------------------------------------------------- #
# Radios
# --------------------------------------------------------------------------- #

async def scan_ble(seconds: float = 8.0, bleak_module=None) -> list[dict]:
    """Bluetooth LE devices advertising the Heart Rate service."""
    bleak = bleak_module or __import__("bleak")
    devices = await bleak.BleakScanner.discover(timeout=seconds, service_uuids=[HR_SERVICE])
    return [{"address": d.address, "name": d.name or ""} for d in devices]


async def run_ble(session: LiveSession, address: str, stop: asyncio.Event, bleak_module=None) -> None:
    bleak = bleak_module or __import__("bleak")

    def on_heart(_sender, data: bytearray) -> None:
        session.add(parse_hr_measurement(bytes(data)))

    def on_rsc(_sender, data: bytearray) -> None:
        session.add(parse_rsc_measurement(bytes(data)))

    def on_power(_sender, data: bytearray) -> None:
        session.add(parse_cycling_power(bytes(data)))

    async with bleak.BleakClient(address) as client:
        await client.start_notify(HR_MEASUREMENT, on_heart)
        for uuid, handler in ((RSC_MEASUREMENT, on_rsc), (POWER_MEASUREMENT, on_power)):
            try:
                await client.start_notify(uuid, handler)
            except Exception:
                pass                                       # not broadcast by this device
        await stop.wait()


def run_ant(session: LiveSession, stop: threading.Event, openant_module=None) -> None:
    """Blocking (run in a thread): the ANT+ heart-rate profile through openant."""
    if openant_module is None:
        from openant.devices import ANTPLUS_NETWORK_KEY
        from openant.devices.heart_rate import HeartRate
        from openant.easy.node import Node
    else:
        Node, HeartRate, ANTPLUS_NETWORK_KEY = (openant_module.Node, openant_module.HeartRate,
                                                openant_module.ANTPLUS_NETWORK_KEY)
    node = Node()
    node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)
    device = HeartRate(node, device_id=0)

    def on_data(page, page_name, data) -> None:
        rate = getattr(data, "heart_rate", None)
        if rate:
            session.add({"heart_rate": rate})

    device.on_device_data = on_data
    worker = threading.Thread(target=node.start, daemon=True)
    worker.start()
    stop.wait()
    try:
        device.close_channel()
    finally:
        node.stop()


class LiveManager:
    """One live session per engine: start (BLE or ANT+), status, stop (CSV)."""

    def __init__(self):
        self.session: LiveSession | None = None
        self._task: asyncio.Task | None = None
        self._stop_async: asyncio.Event | None = None
        self._stop_thread: threading.Event | None = None
        self.error = ""

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, channel: str, session: LiveSession, address: str = "", max_minutes: float = 180,
                    module=None) -> None:
        if self.running:
            raise RuntimeError("a live session is already running: stop it first")
        self.session, self.error = session, ""
        session.channel, session.device = channel, address
        if channel == "ble":
            self._stop_async = asyncio.Event()
            radio = run_ble(session, address, self._stop_async, module)
        else:
            self._stop_thread = threading.Event()
            radio = asyncio.to_thread(run_ant, session, self._stop_thread, module)

        async def guarded() -> None:
            try:
                await asyncio.wait_for(radio, timeout=max(1.0, max_minutes * 60))
            except asyncio.TimeoutError:
                self.error = f"stopped after the {max_minutes:g}-minute limit (garmin.live_max_minutes)"
                if self._stop_thread is not None:
                    self._stop_thread.set()
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"
                logger.warning("Live session ended: %s", self.error)

        self._task = asyncio.create_task(guarded())

    async def stop(self) -> LiveSession | None:
        if self._stop_async is not None:
            self._stop_async.set()
        if self._stop_thread is not None:
            self._stop_thread.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=10)
            except asyncio.TimeoutError:
                self._task.cancel()
        session, self.session, self._task = self.session, None, None
        self._stop_async = self._stop_thread = None
        if session is not None:
            _publish({"type": "stopped", **session.status()})
        return session


def manager_of(services: Presence) -> LiveManager:
    manager = getattr(services, "garmin_live", None)
    if manager is None:
        manager = LiveManager()
        try:
            services.garmin_live = manager
        except AttributeError:
            pass
    return manager
