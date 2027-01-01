"""
TurnResult: what one chat turn did, for benchmarks and scripts (docs/SDK_TOOLS.md "5. Measure a turn"): the answer,
the files changed and their diff, the tests the agent ran, the resources used and the events, built from the turn's
stream and the engine's own record of it.

    async with CarlEgidClient(options) as client:
        result = await client.measure("Fix the failing test")      # one turn, then its TurnResult
        result.files_changed, result.diff, result.tests, result.resources

    result = collect(transport, conversation_id, events)             # sync: events already read by the caller

Sources (all GET, read only):
    GET /api/runs/{chat}                    the chat's runs: the last one recorded by the task store ("source": "store")
    GET /api/runs/{chat}/run/{run}          its Run page: state.files_changed, timeline "patch" (diff) and "test"
                                            events, summary (tokens and model seconds of the recorded model calls)
    GET /api/traces/{chat}                  the names of the chat's trace files (trace_file() reads one)

The evidence is THIS turn's: the run the engine names in the turn's stream (the "history" event's run_id), never
another turn's. With no name (an engine before it), the chat's last run is read only for a turn seen to its final
"done"; a turn whose end never arrived (incomplete) is credited with nothing it did not show.

What the engine did not report stays None, never 0: no recorded model call -> tokens None (the activity numbers of
the stream are used when they exist), no answer from the traces route -> traces None, no test run -> tests None.
Peak VRAM is not sent by the engine: the caller passes what it sampled (peak_vram_mb), else it is None.
"""

from __future__ import annotations

import asyncio
import urllib.parse
from dataclasses import asdict, dataclass, field
from typing import Any

from carlegid_sdk.messages import INCOMPLETE, ResultCollector

STORE = "store"
__all__ = ["TurnResult", "collect", "fetch_run", "latest_run_id", "trace_file", "trace_names",   # the public API
           "turn_result"]


@dataclass
class TurnResult:
    conversation_id: str | None = None
    run_id: str | None = None
    status: str | None = None            # the run's stop status: finished, step_limit, user_stop...
    text: str = ""                       # the final answer
    error: str | None = None             # an "error" event of the turn
    files_changed: list[str] = field(default_factory=list)
    diff: str = ""                       # the patches of the turn, one unified diff after another
    tests: dict | None = None            # the last test run: {command, passed, failed, ok}
    test_runs: list[dict] = field(default_factory=list)
    resources: dict = field(default_factory=dict)   # {wall_s, prompt_tokens, eval_tokens, model_seconds, peak_vram_mb}
    traces: list[str] | None = None      # the chat's trace file names; None when the engine did not list them
    events: list[dict] = field(default_factory=list)
    run: dict | None = None              # the Run page as the engine sent it
    turn_id: str | None = None           # the run the engine named for this turn (None: an engine that does not)
    incomplete: bool = False             # the turn's final event never arrived: its evidence is not credited

    def to_dict(self, with_events: bool = False, with_run: bool = False) -> dict:
        data = asdict(self)
        if not with_events:
            data.pop("events")
        if not with_run:
            data.pop("run")
        return data


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def _get(transport: Any, path: str) -> Any:
    """A GET that never fails the caller: None when the engine refuses or is not reachable."""
    try:
        return transport.request("GET", path, None)
    except Exception:
        return None


def latest_run_id(listing: Any, source: str | None = STORE) -> str | None:
    """The id of the last run of GET /api/runs/{chat} (of that source; None = any)."""
    runs = listing.get("runs") if isinstance(listing, dict) else None
    chosen = [r for r in runs or [] if isinstance(r, dict) and (source is None or r.get("source") == source)]
    return str(chosen[-1]["id"]) if chosen and chosen[-1].get("id") is not None else None


def fetch_run(transport: Any, conversation_id: str, source: str | None = STORE,
              run_id: str | None = None) -> dict | None:
    """The Run page of run_id, else of the chat's last run (None when there is none, or the engine did not answer)."""
    run_id = run_id or latest_run_id(_get(transport, f"/api/runs/{_q(conversation_id)}"), source)
    view = _get(transport, f"/api/runs/{_q(conversation_id)}/run/{_q(run_id)}") if run_id else None
    return view if isinstance(view, dict) else None


def trace_names(transport: Any, conversation_id: str) -> list[str] | None:
    """The chat's trace files (GET /api/traces/{chat}); None when the route did not answer with a list."""
    listing = _get(transport, f"/api/traces/{_q(conversation_id)}")
    if not isinstance(listing, list):
        return None
    return [str(item.get("name")) for item in listing if isinstance(item, dict) and item.get("name")]


def trace_file(transport: Any, conversation_id: str, name: str) -> bytes | None:
    """One trace file as bytes; None when the transport cannot download or the engine refuses."""
    download = getattr(transport, "download", None)
    if download is None:
        return None
    try:
        return download(f"/api/traces/{_q(conversation_id)}/{_q(name)}")
    except Exception:
        return None


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (list, tuple)):
        return len(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _files(state: dict, patches: list[dict]) -> list[str]:
    listed = state.get("files_changed")
    if isinstance(listed, list) and listed:
        return [str(name) for name in listed]
    seen: list[str] = []
    for patch in patches:
        for name in ([patch.get("path")] if patch.get("path") else []) + list(patch.get("files") or []):
            if name and str(name) not in seen:
                seen.append(str(name))
    return seen


def build(events: list[dict] | None, run: dict | None = None, traces: list[str] | None = None, *,
          conversation_id: str | None = None, wall_s: float | None = None,
          peak_vram_mb: int | None = None) -> TurnResult:
    """The TurnResult of a turn from its stream events and its Run page (both optional; nothing is fetched)."""
    events = list(events or [])
    collector = ResultCollector(conversation_id)
    for event in events:
        if isinstance(event, dict):
            collector.add(event)
    incomplete = bool(events) and not collector.finished
    view = run if isinstance(run, dict) else {}
    if collector.turn_id and str((view.get("run") or {}).get("id")) != collector.turn_id:
        view, run = {}, None                         # another turn's run: never this turn's evidence
    info, state, summary = view.get("run") or {}, view.get("state") or {}, view.get("summary") or {}
    timeline = [e for e in view.get("timeline") or [] if isinstance(e, dict)]
    patches = [e for e in timeline if e.get("kind") == "patch"]
    test_runs = [{"command": e.get("command"), "passed": _count(e.get("passed")), "failed": _count(e.get("failed")),
                  "ok": e.get("ok")} for e in timeline if e.get("kind") == "test"]
    stream = collector.stats
    recorded = bool(summary.get("model_calls"))
    resources = {
        "wall_s": wall_s if wall_s is not None else stream.get("elapsed_s"),
        "prompt_tokens": summary.get("prompt_tokens") if recorded else stream.get("prompt_tokens"),
        "eval_tokens": summary.get("eval_tokens") if recorded else stream.get("output_tokens"),
        "model_seconds": summary.get("model_seconds") if recorded else None,
        "peak_vram_mb": peak_vram_mb,
    }
    return TurnResult(conversation_id=collector.conversation_id, run_id=info.get("id"), status=info.get("status"),
                      text=collector.text, error=collector.error or (INCOMPLETE if incomplete else None),
                      files_changed=_files(state, patches),
                      diff="".join(d if d.endswith("\n") else d + "\n" for d in (str(p.get("diff") or "") for p in patches) if d),
                      tests=test_runs[-1] if test_runs else None, test_runs=test_runs, resources=resources,
                      traces=traces, events=events, run=run if isinstance(run, dict) else None,
                      turn_id=collector.turn_id, incomplete=incomplete)


def _this_turns_run(transport: Any, conversation_id: str, events: list[dict] | None,
                    source: str | None) -> dict | None:
    """The Run page of the turn the events belong to (module docstring); None when it cannot be told."""
    if not events:
        return fetch_run(transport, conversation_id, source)          # no stream given: the chat's last turn as such
    seen = ResultCollector(conversation_id)
    for event in events:
        if isinstance(event, dict):
            seen.add(event)
    if seen.turn_id:
        return fetch_run(transport, conversation_id, source, run_id=seen.turn_id)
    return fetch_run(transport, conversation_id, source) if seen.finished else None


def collect(transport: Any, conversation_id: str, events: list[dict] | None = None, *, wall_s: float | None = None,
            peak_vram_mb: int | None = None, source: str | None = STORE) -> TurnResult:
    """The TurnResult of the chat's last turn: its Run page and trace names fetched through `transport`."""
    return build(events, _this_turns_run(transport, conversation_id, events, source),
                 trace_names(transport, conversation_id),
                 conversation_id=conversation_id, wall_s=wall_s, peak_vram_mb=peak_vram_mb)


async def turn_result(transport: Any, conversation_id: str, events: list[dict] | None = None, **options: Any) -> TurnResult:
    """collect() in a worker thread, to be awaited next to a session."""
    return await asyncio.to_thread(collect, transport, conversation_id, events, **options)
