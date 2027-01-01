"""
The run of the trials (scripts/trials/run_all.py builds it): the GPU lane one trial at a time, the CPU lane beside it,
the "if time remains" block after both, every result written as it ends, SUMMARY.md at the end.

The owner's manual pause (owner_pause.py, scripts/trials/pause.py), at any moment:
  - between two trials, during the preparation or before a GPU trial's wait for a free GPU: the next trial is held
    (_hold) until the resume; the held time is not trial time (the GPU lane holds the run's budget);
  - during a GPU trial: supervise.py pauses it in its own mode (pause) or stops it at once (free_gpu): the trial is
    then recorded "paused" (never failed, never not_measured), the GPU is freed once for that pause (the shared
    staging copy, every process the GPU trials started, the run's models in Ollama), and after the resume the trial
    runs again in the same process: from its start (its thrown-away time is given back to the 5 hours) or, for a
    trial with a checkpoint (Trial.resumable: the screens), from its checkpoint (its time stays counted);
  - during a CPU trial: it runs to its end; the next CPU trial is held.
RUN_STATE.json says at every step what the run is doing (pause.py status). After a kill or a restart, `run_all.py
--resume` finds the same: the trials done are kept, a "paused" or interrupted trial runs again, its checkpoint kept.
"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

import owner_pause as op
import supervise
import trial_collect as collect
import trial_plan as plan
import trial_preparation as preparation
import trial_summary as summary
import verdicts as vd

NO_TIME = "no time left in the 5 h"                       # an "if time remains" trial the hard stop leaves out


def _aborted(sup) -> bool:
    abort = getattr(sup, "abort", None)
    return bool(getattr(abort, "is_set", lambda: False)())


def checkpoint_path(out: Path, trial_id: str) -> Path:
    """A trial's own checkpoint (trial_screens.py --checkpoint): kept across an owner's pause and a --resume."""
    return Path(out) / f"{trial_id}.checkpoint.json"


class Runner:
    def __init__(self, ctx: plan.Ctx, trials: list, checks: dict, budget: supervise.Budget,
                 sup: supervise.Supervisor, staging=None, cpu_sup: supervise.Supervisor | None = None,
                 results: dict | None = None, rerun: tuple = (), parallel: bool = True, log=print,
                 control=None, freer=None, models: tuple = (), state: op.RunState | None = None):
        self.ctx, self.trials, self.checks, self.budget, self.sup = ctx, trials, checks, budget, sup
        self.cpu_sup = cpu_sup or sup
        self.staging, self.results, self.rerun = staging, dict(results or {}), set(rerun)
        self.parallel, self.log = parallel, log
        self.rows: dict[str, dict] = {}
        self.cpu_thread: threading.Thread | None = None
        self.budget_spent = False
        self.interrupted = False
        self.control = control or (lambda: op.read_control(ctx.out))
        self.models = tuple(models)
        self.freer = freer or (lambda stop_staging: op.free_gpu(ctx.out, self.models, stop_staging, log=log))
        self.freed_id = ""
        self.state = state
        for item in {id(self.sup): self.sup, id(self.cpu_sup): self.cpu_sup}.values():
            if getattr(item, "control", "absent") is None:     # the supervisor reads the same control file
                item.control = self.control
            if getattr(item, "tick", "absent") is None:
                item.tick = lambda: self._state(force=False)

    # ------------------------------------------------------------------ state and records
    def _state(self, force: bool = True, **fields) -> None:
        if self.state is None:
            return
        rows = self.rows.copy()                          # the other lane may add one meanwhile
        left = [t.id for t in self.trials if (rows.get(t.id) or {}).get("status") in (None, "paused")]
        self.state.update(force=force, **fields, done={key: row["status"] for key, row in rows.items()
                                                       if row["status"] != "paused"},
                          left=left, budget={"used_s": round(self.budget.used(), 1), "cap_s": self.budget.cap_s,
                                             "paused_s": round(self.budget.paused_s, 1),
                                             "owner_paused_s": round(self.budget.owner_paused_s, 1),
                                             "given_back_s": round(self.budget.refunded_s, 1)})

    def _base(self, trial) -> dict:
        return {"trial": trial.id, "item": trial.item, "title": trial.title, "lane": trial.lane,
                "cap_min": trial.cap_min, "reduced": trial.reduced, "checks": trial.checks}

    def _record(self, trial, **fields) -> dict:
        row = {**self._base(trial), **fields, "ended": datetime.now().isoformat(timespec="seconds")}
        summary.write_result(self.ctx.out, row)
        self.rows[trial.id] = row
        if row["status"] != "paused":                  # a paused trial runs again: no verdict line for it yet
            self._verdicts(trial, row)
        self.log(summary.short_text(row))
        self._state()
        return row

    def _verdicts(self, trial, row: dict) -> None:
        """One line per switch the trial judges (its own verdicts, else not_measured with why)."""
        if not getattr(trial, "switches", ()):
            return
        try:
            rows = collect.trial_verdicts(trial, self.ctx, row["status"], row.get("reason", ""))
            vd.replace_trial(self.ctx.out, trial.id, rows)
        except (OSError, ValueError, KeyError) as exc:
            self.log(f"{trial.id}: its verdicts were not written ({exc})")

    def _skip(self, trial, reason: str) -> dict:
        return self._record(trial, status="skipped", reason=reason, active_s=0.0, paused_s=0.0, pauses=[])

    # ------------------------------------------------------------------ the owner's pause
    def _hold(self, gpu_lane: bool, sup: supervise.Supervisor) -> float:
        """While the owner's pause lasts: no trial starts. The GPU lane holds the run's budget and frees the GPU once
        per --free-gpu pause. Seconds held."""
        pause = self.control()
        if not pause:
            return 0.0
        started = sup.clock()
        if gpu_lane:
            self.budget.hold()
        self.log(f"paused by the owner since {pause.get('since')} ({pause.get('mode')}): nothing starts until "
                 "`python scripts/trials/pause.py resume`")
        self._state(state="paused", pause=pause)
        step = sup.control_poll_s if sup.control_poll_s > 0 else sup.poll_s
        while pause and not self.interrupted and not _aborted(sup):
            if gpu_lane and pause.get("mode") == op.FREE_GPU and pause.get("id") != self.freed_id:
                self._free_gpu(pause)
            sup.sleep(step)
            pause = self.control()
        if gpu_lane:
            self.budget.release()
        self._state(state="running", pause=None)
        self.log("the owner resumed the run: it goes on")
        return sup.clock() - started

    def _free_gpu(self, pause: dict) -> None:
        self.freed_id = str(pause.get("id"))

        def stop_staging() -> None:
            if self.staging is not None and self.staging.started:
                self.staging.stop()

        try:
            report = self.freer(stop_staging)
        except Exception as exc:                                # noqa: BLE001 - the pause still holds
            report = {"error": f"{type(exc).__name__}: {exc}"}
            self.log(f"freeing the GPU failed: {report['error']}")
        self._state(freed=self.freed_id, freed_at=datetime.now().isoformat(timespec="seconds"), freed_report=report)

    def _prepare_attempt(self, trial, prior: dict | None) -> float:
        """Before a trial runs: its checkpoint kept after a pause or an interruption (else removed: a fresh run), the
        stale facts of a paused attempt removed. The trial time its paused attempts already counted."""
        paused = bool(prior) and prior.get("status") == "paused"
        if prior and not paused and prior.get("stopped") != "interrupted":
            checkpoint_path(self.ctx.out, trial.id).unlink(missing_ok=True)
        if not paused:
            return 0.0
        for stale in (self.ctx.facts(trial.id), vd.trial_file(self.ctx.out, trial.id)):
            stale.unlink(missing_ok=True)
        return float(prior.get("spent_before_s") or 0) + (float(prior.get("active_s") or 0)
                                                          if prior.get("counted") else 0.0)

    # ------------------------------------------------------------------ a trial
    def run_trial(self, trial, sup: supervise.Supervisor) -> dict:
        """The trial to its end; stopped by the owner's --free-gpu, it runs again after the resume (same process)."""
        while True:
            row = self._attempt(trial, sup)
            if row.get("status") != "paused" or self.interrupted or _aborted(sup):
                return row

    def _attempt(self, trial, sup: supervise.Supervisor) -> dict:
        if trial.id in self.results and summary.done(self.results, trial.id) and trial.id not in self.rerun:
            self.rows[trial.id] = self.results[trial.id]
            self.log(f"{trial.id}: already {self.results[trial.id]['status']} in this folder (--resume)")
            return self.results[trial.id]
        prior = self.rows.get(trial.id) or self.results.get(trial.id)
        gpu = trial.lane == plan.GPU
        while True:
            self._hold(gpu, sup)
            if self.interrupted or _aborted(sup):
                return self._skip(trial, "the run was interrupted (Ctrl+C)")
            if self.budget.left() <= 0:
                self.budget_spent = True
                return self._skip(trial, "the 5-hour cap of trial time was reached before it")
            if trial.own_staging and self.staging is not None and self.staging.started:
                self.staging.stop()                               # it starts its own copy on the same ports
                self.log(f"{trial.id}: the trials' staging engine stopped (the trial starts its own)")
            if trial.staging and self.staging is not None and not self.staging.started and not self.ctx.staging_error:
                self.ctx.staging_error = self.staging.start() or ""   # before the first trial that needs it
            reason = plan.skip_reason(trial, self.checks, self.ctx)
            if reason:
                return self._skip(trial, reason)
            waited = sup.wait_free(cool_c=trial.cool_c) if gpu else 0.0
            if waited == supervise.OWNER:
                continue                                          # the owner paused meanwhile: hold, then again
            if waited < 0:
                return self._record(trial, status="stopped", reason="the GPU stayed busy too long before it",
                                    active_s=0.0, paused_s=0.0, pauses=[])
            break
        carried = self._prepare_attempt(trial, prior)
        started = datetime.now().isoformat(timespec="seconds")
        cap_s = trial.cap_min * 60                         # the run's budget is checked beside it (supervise.py)
        log_path = self.ctx.out / f"{trial.id}.log"
        env = {**self.ctx.env(trial.staging), **op.trial_env(self.ctx.out, trial.lane)}
        self._state(state="running", current={trial.lane: {"trial": trial.id, "started": started}})
        outcome = sup.run(trial.command(self.ctx), env, plan.ROOT, log_path, cap_s, trial.pause, self.ctx.engine, gpu)
        self._state(current={trial.lane: None})
        if outcome.stopped == "owner":
            resumable = bool(getattr(trial, "resumable", False))
            if not resumable:
                self.budget.refund(outcome.active_s)     # thrown away: the rerun counts from its start
            return self._record(trial, status="paused", reason=(
                f"{op.OWNER_REASON} (pause.py --free-gpu) after {outcome.active_s / 60:.1f} min of trial time: it "
                f"runs again from {'its checkpoint' if resumable else 'its start'} after the resume"),
                started=started, **outcome.as_dict(), counted=resumable, spent_before_s=carried, log=log_path.name)
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
        found = collect.COLLECTORS[trial.collect](trial, self.ctx, outcome.exit_code, log_text)
        status, reason = found["status"], ""
        if outcome.stopped:
            status = "stopped"
            reason = {"cap": f"its cap of {trial.cap_min:g} min was reached",
                      "budget": "the 5-hour cap of trial time was reached",
                      "pause": "the GPU stayed busy too long",
                      "interrupted": "the run was interrupted"}[outcome.stopped]
            self.budget_spent = self.budget_spent or outcome.stopped == "budget"
        contended = (f"{outcome.yielded} staging turn(s) were stopped for your chat or your pause: the work in flight "
                     f"counts as contended; run it again with --resume --rerun {trial.id}") if outcome.yielded else ""
        return self._record(trial, status=status, reason=reason, started=started, **outcome.as_dict(),
                            numbers=found["numbers"], text=found["text"], contended=contended,
                            log=log_path.name, spent_before_s=carried)

    # ------------------------------------------------------------------ the lanes
    def _cpu_lane(self) -> None:
        for trial in [trial for trial in self.trials if trial.lane == plan.CPU]:
            self.run_trial(trial, self.cpu_sup)

    def _open_cpu_lane(self) -> None:
        if self.cpu_thread is not None:
            return
        if self.parallel:
            self.cpu_thread = threading.Thread(target=self._cpu_lane, name="trials-cpu-lane", daemon=True)
            self.cpu_thread.start()
        else:
            self.cpu_thread = threading.Thread()          # the tests: the CPU lane in place, before the next trial
            self._cpu_lane()

    def _join_cpu_lane(self) -> None:
        if self.cpu_thread is not None and self.cpu_thread.is_alive():
            self.log("waiting for the CPU lane to end before a trial that measures times")
            while self.cpu_thread.is_alive():
                self._hold(True, self.sup)                # the owner's pause meanwhile: held, the GPU freed
                self.cpu_thread.join(timeout=max(getattr(self.sup, "control_poll_s", 1.0), 0.5))

    def _if_time(self, trial) -> dict:
        """A trial of the "if time remains" block: run only when the trial time left is at least its cap."""
        self._hold(True, self.sup)                        # the time left is read after the owner's pause
        left = self.budget.left()
        done = trial.id in self.results and summary.done(self.results, trial.id) and trial.id not in self.rerun
        if not done and left < trial.cap_min * 60:
            return self._skip(trial, f"{NO_TIME} ({left / 60:.0f} min left, its cap is {trial.cap_min:g} min)")
        return self.run_trial(trial, self.sup)

    def run(self) -> list[dict]:
        gpu = [trial for trial in self.trials if trial.lane == plan.GPU and not getattr(trial, "if_time", False)]
        later = [trial for trial in self.trials if getattr(trial, "if_time", False)]
        self._state(state="running", models=list(self.models))
        try:
            for trial in gpu:
                if trial.opens_cpu_lane:
                    self._open_cpu_lane()
                if trial.quiet:
                    self._join_cpu_lane()
                self.run_trial(trial, self.sup)
            self._open_cpu_lane()
            self._join_cpu_lane()
            for trial in later:                            # after both lanes: the CPU is quiet, times hold
                self._if_time(trial)
        except KeyboardInterrupt:
            self.interrupted = True
            self.log("interrupted: the trials left are recorded as skipped")
            for sup in (self.sup, self.cpu_sup):
                sup.abort.set()
            if self.cpu_thread is not None and self.cpu_thread.is_alive():
                self.cpu_thread.join(timeout=supervise.GRACE_S * 3)
            for trial in self.trials:
                if trial.id not in self.rows:
                    self._skip(trial, "the run was interrupted (Ctrl+C)")
        finally:
            if self.budget.hold_since is not None:
                self.budget.release()
            if self.staging is not None:
                self.staging.stop()
        rows = [self.rows.get(trial.id) or self._skip(trial, "not reached") for trial in self.trials]
        path = summary.write_summary(self.ctx.out, rows, plan.SKIPPED_BY_OWNER, plan.PENDING_LATER,
                                     self.budget.used(), self.budget.paused_s, self.budget_spent,
                                     owner_paused_s=self.budget.owner_paused_s, given_back_s=self.budget.refunded_s,
                                     preparation=preparation.summary_line(self.ctx.preparation))
        words = vd.plain_words(vd.read_all(self.ctx.out))
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write("\n## Switches\n\n" + "\n".join(f"- {line}" for line in words) + "\n")
        for line in words:
            self.log(line)
        self._state(state="interrupted" if self.interrupted else "finished", current={"gpu": None, "cpu": None})
        return rows
