"""
OpenTelemetry export of the chat turns (telemetry.enabled, OFF by default; docs in TelemetrySettings) and the
Prometheus pull endpoint of the same metrics (telemetry.prometheus, OFF by default: GET /metrics).

    configure(settings, headers=None)  at start: builds the exporter when telemetry is on, the endpoint acceptable and
                                       the optional opentelemetry-sdk package installed; otherwise nothing (a log
                                       line says why once). headers: a callable returning the collector headers
                                       text from the secret store ("name=value,name=value"). With
                                       telemetry.prometheus the metric store is kept even without the export
    exporter()                         the running OtlpExporter, None when off (the one check a turn pays)
    metrics()                          the MetricStore the turns record into (metric_store.py), None when both are off
    active()                           a turn has an observer to attach (exporter or metric store)
    status(settings)                   {state, detail} for the doctor: off | not_installed | no_endpoint |
                                       bad_endpoint | on

What is exported comes from the recorders the turn already has (the turn trace's observers,
engine/agents/runs/turn_telemetry.py); this package only holds the exporter (otlp_exporter.py) and the OTLP/HTTP JSON
encoding (otlp.py), the metric store (metric_store.py) and the Prometheus text format (prometheus.py). Off, nothing of
opentelemetry is imported and no observer is attached: zero cost. With only telemetry.prometheus on, the turns record
their metrics (no span is built) and nothing leaves the computer.
"""

from __future__ import annotations

import logging
from importlib import metadata
from typing import Any, Callable

logger = logging.getLogger(__name__)

SDK_DISTRIBUTION = "opentelemetry-sdk"
OFF, NOT_INSTALLED, NO_ENDPOINT, BAD_ENDPOINT, ON = "off", "not_installed", "no_endpoint", "bad_endpoint", "on"

_exporter: Any = None
_metrics: Any = None


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #

def sdk_installed() -> bool:
    """The optional SDK is installed (read from the package metadata: nothing of it is imported)."""
    try:
        metadata.distribution(SDK_DISTRIBUTION)
        return True
    except metadata.PackageNotFoundError:
        return False


def status(settings: Any) -> dict[str, str]:
    """Why the export runs or not: {"state": one of the states above, "detail": endpoint or reason}."""
    from engine.core.platform.network import credential_url_problem

    config = getattr(settings, "telemetry", None)
    if config is None or not getattr(config, "enabled", False):
        return {"state": OFF, "detail": ""}
    endpoint = str(getattr(config, "otlp_endpoint", "") or "").strip()
    if not sdk_installed():
        return {"state": NOT_INSTALLED, "detail": SDK_DISTRIBUTION}
    if not endpoint:
        return {"state": NO_ENDPOINT, "detail": "telemetry.otlp_endpoint"}
    problem = credential_url_problem(endpoint)
    if problem:
        return {"state": BAD_ENDPOINT, "detail": problem}
    return {"state": ON, "detail": endpoint}


def exporter() -> Any:
    return _exporter


def metrics() -> Any:
    return _metrics


def active() -> bool:
    return _exporter is not None or _metrics is not None


def prometheus_enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "telemetry", None), "prometheus", False))


# --------------------------------------------------------------------------- #
# Start
# --------------------------------------------------------------------------- #

def configure(settings: Any, headers: Callable[[], str] | None = None) -> Any:
    """The exporter of these settings (None when the export does not run; see status())."""
    global _exporter, _metrics
    _exporter = _metrics = None
    if prometheus_enabled(settings):
        from engine.core.telemetry.metric_store import MetricStore
        _metrics = MetricStore()
    state = status(settings)
    if state["state"] == OFF:
        return None
    if state["state"] != ON:
        logger.warning("Telemetry export not started (%s: %s)", state["state"], state["detail"])
        return None
    from engine.core.telemetry.otlp_exporter import OtlpExporter, sdk_parts

    config = settings.telemetry
    resource, ids = sdk_parts(str(config.service_name or "carlegid"))
    _exporter = OtlpExporter(str(config.otlp_endpoint).strip(), resource=resource, ids=ids,
                             headers=headers, timeout_s=float(config.timeout_s or 10), metrics=_metrics)
    _metrics = _exporter.metrics                        # one store: the export and GET /metrics read the same
    logger.info("Telemetry export to %s", _exporter.endpoint)
    return _exporter


def reset() -> None:
    """No exporter and no metric store (tests, settings changed)."""
    global _exporter, _metrics
    _exporter = _metrics = None


__all__ = ["BAD_ENDPOINT", "NOT_INSTALLED", "NO_ENDPOINT", "OFF", "ON", "active", "configure", "exporter", "metrics",
           "prometheus_enabled", "reset", "sdk_installed", "status"]
