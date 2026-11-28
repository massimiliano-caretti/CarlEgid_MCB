"""
The self-calibration of llama-server's -t / -tb / -ub wired into the backend (P3-17, llamacpp.self_calibration, off).

When it acts:
  - only at a NATURAL start of the server (the first request after an idle stop, another model, a larger context):
    calibration never starts, restarts or stops a server by itself, never sends a request of its own and never
    holds a chat back (the 0.3 s CPU look is taken while the model is about to load anyway, and skipped once the
    search is settled);
  - a candidate is tried only when the CPU is idle before the start (other work <= probe.IDLE_SHARE of all cores);
    a busy CPU, an unknown CPU or a settled search start with the incumbent;
  - a request's speed is a sample only when it ran alone on the server and the rest of the machine stayed idle
    during it (CpuWindow: the CPU of every process but the server's).
Safe fallback: a candidate that fails to start is rejected and the SAME start goes on at once with the incumbent
(not counted as a crash); a first sample far slower than the incumbent rejects it (the next natural start uses the
incumbent); options the user set (llamacpp.threads, or -t / -tb / -ub in llamacpp.extra_args) and options this
build does not list in --help are never searched. Off = no file, no probe, the command line as before.
"""

from __future__ import annotations

from dataclasses import replace

from engine.llm.backends.llamacpp.calibration import probe, search
from engine.llm.backends.llamacpp.calibration.search import Choice, TuneConfig
from engine.llm.backends.llamacpp.calibration.store import FILE_NAME, CalibrationStore
from engine.llm.backends.llamacpp.common import logger

# option -> (the flag this build must list, every spelling a user may put in llamacpp.extra_args)
OPTION_FLAGS = {"threads": ("--threads", ("-t", "--threads")),
                "threads_batch": ("--threads-batch", ("-tb", "--threads-batch")),
                "ubatch": ("--ubatch-size", ("-ub", "--ubatch-size"))}


class CalibrationMixin:
    """Needs _settings, _data_dir, _server and _active of the backend."""

    _calibration: CalibrationStore | None = None

    def _calibration_on(self) -> bool:
        return bool(getattr(self._settings, "self_calibration", False))

    def _calibration_store(self) -> CalibrationStore:
        if self._calibration is None:
            self._calibration = CalibrationStore(self._data_dir / FILE_NAME)
        return self._calibration

    def _user_threads(self) -> int:
        return max(0, int(getattr(self._settings, "threads", 0) or 0))

    def _fixed_options(self, features) -> tuple[str, ...]:
        """Options the search leaves alone: set by the user, or not listed by this build."""
        extra = {str(arg).split("=", 1)[0] for arg in (getattr(self._settings, "extra_args", None) or [])}
        fixed = []
        for option, (flag, spellings) in OPTION_FLAGS.items():
            if not features.has(flag) or extra & set(spellings) or (option == "threads" and self._user_threads()):
                fixed.append(option)
        return tuple(fixed)

    async def _calibration_choice(self, model: str, features, binary: str, cpu_layers: int,
                                  gpu_total_mb: int) -> Choice:
        """The CPU options of this start (the user's llamacpp.threads when off)."""
        plain = Choice(TuneConfig(threads=self._user_threads()))
        if not self._calibration_on():
            return plain
        try:
            store, fixed = self._calibration_store(), self._fixed_options(features)
            key = store.key(probe.fingerprint(gpu_total_mb, binary), model)
            state = store.get(key)
            if state is None or tuple(state.get("fixed") or ()) != fixed:
                state = {**search.new_state(*probe.core_counts(), fixed=fixed), "fixed": list(fixed)}
            idle = False if state.get("settled") else probe.is_idle(await probe.other_cpu_share())
            config, trial = search.choose(state, int(cpu_layers), idle)
            store.put(key, state)
        except Exception as exc:                             # never stops a start
            logger.warning("llama.cpp calibration skipped for %s: %s", model, exc)
            return plain
        if "threads" in fixed and self._user_threads():
            config = replace(config, threads=self._user_threads())
        if trial:
            logger.info("llama-server calibration: %s tries %s (idle CPU, natural start)", model, config.label)
        return Choice(config, trial, key)

    def _calibration_fallback(self, choice: Choice, reason: str) -> Choice:
        """A trial that failed to start: rejected; the incumbent for the same start."""
        state = self._calibration_store().get(choice.key) if choice.key else None
        if state is None:
            return Choice(TuneConfig(threads=self._user_threads()))
        search.failed(state, choice.config, reason)
        self._calibration_store().put(choice.key, state)
        config = search.incumbent(state)
        if self._user_threads():
            config = replace(config, threads=self._user_threads())
        logger.warning("llama-server calibration: %s did not start (%s): back to %s", choice.config.label,
                       reason[:120], config.label)
        return Choice(config, False, choice.key)

    # ------------------------------------------------------------------ #
    # Samples of the requests
    # ------------------------------------------------------------------ #

    def _calibration_window(self):
        """Opened when a request has the server (after _acquire): None when off or nothing is calibrated."""
        server = self._server
        choice = getattr(server, "calibration", None)
        if not self._calibration_on() or choice is None or not choice.key:
            return None
        return server, probe.CpuWindow.open(getattr(server, "pid", None)), self._active == 1

    def _calibration_observe(self, ticket, timings: dict | None) -> None:
        """One finished request: a sample of its config when it ran alone on an otherwise idle machine."""
        if ticket is None:
            return
        try:
            self._calibration_sample(*ticket, timings)
        except Exception as exc:                             # never breaks the answer
            logger.debug("llama.cpp calibration sample dropped: %s", exc)

    def _calibration_sample(self, server, window, solo: bool, timings: dict | None) -> None:
        if not solo or self._active != 1 or self._server is not server or window is None:
            return
        if not probe.is_idle(window.other_share()):
            return
        sample = search.sample_from_timings(timings)
        if not sample:
            return
        choice: Choice = server.calibration
        store = self._calibration_store()
        state = store.get(choice.key)
        if state is None:
            return
        outcome = search.record(state, choice.config, int(server.cpu_moe_layers), sample)
        store.put(choice.key, state)
        if outcome:
            logger.info("llama-server calibration of %s: %s %s (%s)", server.model, choice.config.label, outcome,
                        (state.get("history") or [{}])[-1].get("why", ""))

    def calibration_status(self) -> dict:
        """Per machine + model: the options in use, whether the search is settled, its last events (read-only)."""
        if not self._calibration_on() and self._calibration is None:
            return {"enabled": False, "entries": {}}
        entries = self._calibration_store().entries()
        return {"enabled": self._calibration_on(),
                "entries": {key: {"incumbent": search.incumbent(state).label, "settled": bool(state.get("settled")),
                                  "starts": int(state.get("starts") or 0), "history": state.get("history") or []}
                            for key, state in entries.items()}}
