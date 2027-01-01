"""
The coding benchmark's engine calls through carlegid_sdk (--transport sdk; scripts/bench/coding_bench_turns.py keeps the
reference httpx path, the default). Same requests, same bodies, same row: the stream is counted and the Run page read
with coding_bench_turns' own functions (count_event, log_event, numbers_from_view), so only the transport differs.

  transport     carlegid_client.CarlEgidClient (the SDK's Transport: request / stream / download), its read timeout the
                bench client's (READ_TIMEOUT_S); CARLEGID_TOKEN as every SDK script
  stream_turn   the SSE stream read in a worker thread; the budget stop (POST /api/chat/<id>/stop) and the grace after
                it (STOP_GRACE_S) as the httpx path; no event for READ_TIMEOUT_S = the row's read_timeout
  run data      carlegid_sdk.turn_result.collect (the last stored run's page, the trace names) + trace_file; the
                SDK's TurnResult (files changed, diff, tests run, resources) is saved as turn.json in the task's
                artifacts, next to run.json (the row itself does not change)
  rollback      carlegid_sdk.runs.checkpoints / restore_checkpoint
"""

from __future__ import annotations

import asyncio
import json
import queue
import sys
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "integrations" / "python-client") not in sys.path:
    sys.path.insert(0, str(ROOT / "integrations" / "python-client"))

from carlegid_client import CarlEgidClient, CarlEgidError  # noqa: E402
from carlegid_sdk import runs as sdk_runs  # noqa: E402
from carlegid_sdk import turn_result as sdk_turn  # noqa: E402

import coding_bench_scenarios as scenarios  # noqa: E402
import coding_bench_turns as turns  # noqa: E402
from coding_bench_tasks import _is_doc_path, snapshot_files  # noqa: E402

READ_TIMEOUT_S = 3600.0        # the read timeout of run_coding_bench.py's httpx client
POLL_S = 0.5
# text deltas are not kept for the TurnResult: the memory of a long turn (docs/research/2026-12-01-bench_infra-...)
DELTAS = ("token", "thinking")
CLOSED_BY_BENCH = "stream closed by the benchmark: the turn did not end after the stop request"
_END = object()
_ENGINES: dict[str, "SdkEngine"] = {}


def _q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


def engine(base: str) -> "SdkEngine":
    """One SdkEngine (one SDK transport) per engine URL for the whole run."""
    if base not in _ENGINES:
        _ENGINES[base] = SdkEngine(CarlEgidClient(base or None, timeout=READ_TIMEOUT_S))
    return _ENGINES[base]


class SdkEngine:
    def __init__(self, transport, read_timeout_s: float = READ_TIMEOUT_S, stop_grace_s: float | None = None):
        self.transport = transport
        self.read_timeout_s = read_timeout_s
        self.stop_grace_s = turns.STOP_GRACE_S if stop_grace_s is None else stop_grace_s
        self._events: dict[str, list[dict]] = {}      # raw events per chat, until collect_run_data builds the TurnResult

    def _request(self, method: str, path: str, body=None, quiet: bool = False):
        """quiet: an error status is ignored as the httpx path ignores it (the engine not reachable still raises)."""
        try:
            return self.transport.request(method, path, body)
        except CarlEgidError as exc:
            if quiet and exc.status:
                return None
            raise

    def create_chat(self, temporary: bool = True) -> str:
        return self._request("POST", "/api/conversations", {"temporary": temporary})["id"]

    def set_code_folder(self, conversation_id: str, folder: Path) -> None:
        self._request("PATCH", f"/api/conversations/{_q(conversation_id)}", {"code_folder": str(folder)})

    def enable_trace(self, conversation_id: str) -> None:
        try:
            self._request("PUT", f"/api/runs/{_q(conversation_id)}/trace", {"mode": "always"})
        except CarlEgidError:
            pass

    def delete(self, conversation_id: str) -> None:
        try:
            self._request("DELETE", f"/api/conversations/{_q(conversation_id)}")
        except CarlEgidError:
            pass

    def delete_v1(self, conversation_id: str) -> None:
        self._request("DELETE", f"/api/conversations/{_q(conversation_id)}", quiet=True)

    def answers(self, conversation_id: str) -> list[dict]:
        try:
            chat = self._request("GET", f"/api/conversations/{_q(conversation_id)}") or {}
        except CarlEgidError:
            return []
        return scenarios.answers_of(chat.get("messages") or [] if isinstance(chat, dict) else [])

    def final_text(self, conversation_id: str) -> str | None:
        try:
            chat = self._request("GET", f"/api/conversations/{_q(conversation_id)}") or {}
        except CarlEgidError:
            return None
        return scenarios.final_text_of(chat.get("messages") or []) if isinstance(chat, dict) else None

    # -- the turn -----------------------------------------------------------

    def stream_turn(self, body: dict, *, budget_s: float | None = None, events_log: list[dict] | None = None,
                    on_cap=None) -> dict:
        """coding_bench_turns.stream_turn through the SDK transport: the same stats for the same stream."""
        stats = turns.new_turn_stats()
        conversation_id = body.get("conversation_id")
        collected = self._events.setdefault(str(conversation_id), [])
        items: queue.Queue = queue.Queue()
        stopped: list[float] = []
        abandoned = threading.Event()        # the reader gave up (grace or read timeout): stop queueing, close the stream

        def read() -> None:
            stream = None
            try:
                stream = self.transport.stream("/api/chat", body)
                for event in stream:
                    if abandoned.is_set():                 # closed at the next event, as httpx closes its response
                        break
                    items.put(event)
            except BaseException as exc:                   # handed to the reader
                items.put(exc)
            finally:
                if stream is not None and hasattr(stream, "close"):
                    try:
                        stream.close()                     # the generator's `with` closes the HTTP response
                    except Exception:
                        pass
            items.put(_END)

        def stop() -> None:
            stats["timed_out"] = True
            if on_cap is not None:
                on_cap()                                   # the working copy at the cap (cap_snapshot.py)
            stopped.append(time.monotonic())
            try:
                self.transport.request("POST", f"/api/chat/{_q(conversation_id)}/stop", None)
            except CarlEgidError:
                pass

        threading.Thread(target=read, name="bench-sdk-stream", daemon=True).start()
        timer = threading.Timer(budget_s, stop) if budget_s and conversation_id else None
        if timer is not None:
            timer.daemon = True
            timer.start()
        last_phase, last_event = None, time.monotonic()
        try:
            while True:
                try:
                    item = items.get(timeout=POLL_S)
                except queue.Empty:
                    now = time.monotonic()
                    if stopped and now - stopped[0] >= self.stop_grace_s:
                        stats["errors"].append(CLOSED_BY_BENCH)     # the stream is left to its daemon thread
                        break
                    if now - last_event >= self.read_timeout_s:     # the engine never answered: check_not_run
                        stats["errors"].append(f"ReadTimeout: no event for {self.read_timeout_s:g} s")
                        stats["read_timeout"] = True
                        break
                    continue
                last_event = time.monotonic()
                if item is _END:
                    break
                if isinstance(item, CarlEgidError) and item.status:   # an error status: no event, as httpx reads it
                    break
                if isinstance(item, BaseException):
                    if stats["timed_out"]:                    # closed after the stop request, as the httpx path
                        stats["errors"].append(CLOSED_BY_BENCH)
                        break
                    raise item
                if not isinstance(item, dict):
                    continue
                if item.get("type") not in DELTAS:       # text deltas: the answer comes with message_end
                    collected.append(item)
                if turns.count_event(stats, item):
                    self._request("POST", f"/api/permissions/{_q(item['request_id'])}", {"decision": "allow_once"},
                                  quiet=True)
                last_phase = turns.log_event(events_log, item, last_phase)
        finally:
            abandoned.set()
            if timer is not None:
                timer.cancel()
        return stats

    def collect_run_data(self, conversation_id: str, artifacts: Path | None, wall_s: float | None = None,
                         peak_vram_mb: int | None = None) -> dict:
        """coding_bench_turns.collect_run_data from the SDK's TurnResult; the TurnResult saved as turn.json."""
        result = sdk_turn.collect(self.transport, conversation_id, self._events.pop(str(conversation_id), []),
                                  wall_s=wall_s, peak_vram_mb=peak_vram_mb)
        numbers = turns.numbers_from_view(result.run, artifacts)
        turns.keep_context(numbers, artifacts, self._context(conversation_id))
        if artifacts is not None:
            for name in result.traces or []:
                if not turns.TRACE_NAME.match(name):
                    continue
                content = sdk_turn.trace_file(self.transport, conversation_id, name)
                if content is not None:
                    turns.save_trace(artifacts, name, content)
                    numbers["trace_files"] += 1
            artifacts.mkdir(parents=True, exist_ok=True)
            (artifacts / "turn.json").write_text(json.dumps(result.to_dict(), ensure_ascii=False, default=str),
                                                 encoding="utf-8")
        return numbers

    def _context(self, conversation_id: str) -> dict | None:
        """The turn's context breakdown, as coding_bench_turns.collect_run_data reads it (None when not given)."""
        download = getattr(self.transport, "download", None)
        if download is None:
            return None
        try:
            return json.loads(download(f"/api/conversations/{urllib.parse.quote(str(conversation_id), safe='')}/context"))
        except Exception:
            return None

    def rollback_check(self, conversation_id: str, work_dir: Path, before: dict[str, str]) -> bool | None:
        """coding_bench_turns.rollback_check through carlegid_sdk.runs."""
        try:
            points = asyncio.run(sdk_runs.checkpoints(self.transport, conversation_id))
        except Exception:
            return None
        if not isinstance(points, list) or not points:
            return None
        first = min(points, key=lambda point: int(point.get("id") or 0))
        try:
            asyncio.run(sdk_runs.restore_checkpoint(self.transport, conversation_id, str(first["id"])))
        except CarlEgidError:
            return False
        after = snapshot_files(work_dir)
        return ({k: v for k, v in after.items() if not _is_doc_path(k)}
                == {k: v for k, v in before.items() if not _is_doc_path(k)})
