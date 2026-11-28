"""Answer of the API monitor's route (engine/api/routes/system/api_monitor.py, UNS-21): the fields the page reads."""

from __future__ import annotations

from engine.api.contracts import Contract, Number


class ApiMonitorSnapshot(Contract):
    """The last /v1 requests newest first, their totals per endpoint and model (kept window and since the start)."""

    enabled: bool
    size: int
    kept: int
    total: int
    since: Number
    records: list[dict]
    window: list[dict]
    lifetime: list[dict]
