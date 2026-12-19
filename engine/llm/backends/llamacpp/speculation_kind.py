"""
Speculation per turn kind (INF-6, llamacpp.speculation_per_turn; off by default = the start's speculation as before).

Measured (the inference-speed study of 25 November 2026, TODO_LIST.md INF-6): prompt-lookup n-gram speculation (ngram-mod)
accepted 1.6-11% of its drafts on free chat, while prompt lookup is cited up to ~2x on edit / quote-the-context
tasks. So n-grams only where the answer repeats the prompt: code-edit and quoting turns (engine/llm/context/
request_kind.py), never on free chat.

Per start, not per request: llama-server b12359 parses no speculative field in /completion or /v1/chat/completions
(no `speculative.*` / `n_draft` key in its request parser; checked on the binary 2026-11-26), only --spec-type at
start. So:
  - the kind of the request that STARTS the server picks its n-gram mode; a restart the server needs anyway (a
    larger context, another model) picks again from its own request's kind;
  - never a restart for the mode: a start costs the model load plus a cold re-read of the prompt (tens of seconds,
    60 s measured for 17-35k tokens) against a few seconds n-grams may save on one answer; the idle timeout
    (llamacpp.idle_timeout_s) ends the server between sessions, so the next session's first turn chooses;
  - a model's own draft (MTP / EAGLE / llamacpp.draft_model) is kept whatever the kind: only n-gram args change;
  - every answered request records its acceptance and speed per kind and mode (engine/llm/speeds/speculation.py),
    the mismatches (an edit on a server started for chat) included: the cost of never restarting, measured.

The drafter rule (llamacpp.draft_rule, engine/llm/speeds/drafter_gain.py): once the calibration measured a model's
speculation with and without it (its draft file, its MTP head or n-grams alike), the start keeps it only for the kinds
where it was at least llamacpp.draft_min_gain faster, and leaves it out (not loaded: its VRAM goes to the experts)
when it loses on every kind. b13043 still parses no speculative field per request (tools/server/server-schema.cpp:
the "speculative.n_max / n_min / p_min / type" fields are inside "#if 0"; "speculative.types" is only written back in
the answer's settings), so the choice is made at the start by the kind of the request that starts the server, as
above, never with a restart. Without a measure of this drafter the static rule above applies (or nothing: as
configured). The calibration forces a model's next starts with or without its drafter (force_draft).
"""

from __future__ import annotations

import asyncio

from engine.llm.backends.llamacpp.common import logger
from engine.llm.context import request_kind

NGRAM_KINDS = frozenset({request_kind.EDIT, request_kind.QUOTE})
NONE = "none"


def mode_of(args: list[str]) -> str:
    """What a start's speculation args run: a --spec-type value, "draft" (a draft model alone) or "none"."""
    if "--spec-type" in args[:-1]:
        return args[args.index("--spec-type") + 1]
    return "draft" if "--model-draft" in args else NONE


def is_ngram(args: list[str]) -> bool:
    """Prompt-lookup only (no draft model): the one kind of speculation this choice may switch off."""
    return mode_of(args).startswith("ngram") and "--model-draft" not in args


def for_kind(args: list[str], kind: str | None) -> list[str]:
    """The start's speculation args for the kind of its request: n-grams only on edit / quote, a draft never changed."""
    if not is_ngram(args) or kind in NGRAM_KINDS:
        return list(args)
    return []


class SpeculationKindMixin:
    """Needs _settings, _server and _data_dir of the backend."""

    def _init_speculation(self) -> None:
        self._draft_forced: dict[str, bool] = {}         # model -> its next starts with / without its speculation
        self._speculation_why = ""                         # why the last start kept or left out its speculation
        self._last_machine = ""                            # machine key of the last start (the status's measures)

    def _per_turn_on(self) -> bool:
        return bool(getattr(self._settings, "speculation_per_turn", False))

    def _rule_on(self) -> bool:
        return bool(getattr(self._settings, "draft_rule", False))

    def force_draft(self, model: str, on: bool | None) -> None:
        """The drafter calibration: the next starts of `model` with its speculation (True) or without it (False);
        None = the rule again."""
        if on is None:
            self._draft_forced.pop(model, None)
        else:
            self._draft_forced[model] = bool(on)

    def _rule_choice(self, args: list[str], model: str, machine: str, kind: str | None) -> tuple[bool | None, str]:
        """(on, why) of the drafter rule for this start; None = no measure of THIS drafter (as configured)."""
        from engine.llm.speeds import drafter_gain

        entry = drafter_gain.store_at(self._data_dir).get(model, machine)
        if entry is None or entry.get("drafter") != drafter_gain.drafter_key(args):
            return None, ""
        net = getattr(self, "drafter_net", None)      # RT-9 engines.drafter_per_task: the net gain per kind, its VRAM
        if net is not None:
            on, why = net.choose(entry, kind)
            if on is not None:
                return on, why
        return drafter_gain.choose(entry, drafter_gain.min_gain(self._settings), kind)

    def _speculation_for_turn(self, args: list[str], model: str = "",
                              machine: str = "") -> tuple[list[str], str | None]:
        """(args of this start, the request kind that chose them); off = the args unchanged. With `model` (and the
        machine key), a forced calibration start or the drafter rule decide first."""
        self._speculation_why = ""
        if machine:
            self._last_machine = machine
        if model and args:
            kind = request_kind.current()
            forced = self._draft_forced.get(model)
            on, why = (forced, "drafter calibration") if forced is not None else \
                self._rule_choice(args, model, machine, kind) if self._rule_on() else (None, "")
            if on is not None:
                self._speculation_why = why
                logger.info("llama-server for %s started %s its %s speculation (%s)", model,
                            "with" if on else "without", mode_of(args), why)
                return (list(args) if on else []), kind
        if not self._per_turn_on():
            return args, None
        kind = request_kind.current()
        chosen = for_kind(args, kind)
        if chosen != args:
            logger.info("llama-server started for a %s turn: n-gram speculation off until its next start",
                        kind or "non-turn")
        elif is_ngram(args):
            logger.info("llama-server started for a %s turn: %s speculation on until its next start", kind,
                        mode_of(args))
        return chosen, kind

    def _mark_speculation(self, server, args: list[str], kind: str | None, machine: str) -> None:
        server.speculation, server.speculation_kind, server.speed_machine = mode_of(args), kind, machine
        server.speculation_why = self._speculation_why

    async def _speculation_observe(self, model: str, timings: dict | None) -> None:
        """One answered request: its draft acceptance and speed under its kind and the server's mode (never raises)."""
        server = self._server
        if not self._per_turn_on() or server is None or not timings:
            return
        try:
            from engine.llm.speeds.speculation import stats_at

            stats = stats_at(self._data_dir)
            await asyncio.to_thread(stats.record, model, getattr(server, "speed_machine", ""),
                                    request_kind.current(), getattr(server, "speculation", NONE), dict(timings))
        except Exception as exc:                      # a measurement: never a reason to fail the answer
            logger.debug("Speculation speeds not recorded: %s", exc)

    def speculation_state(self) -> dict:
        """Settings > Models: the switch, the running server's mode and the kind that chose it."""
        server = self._server
        return {"per_turn": self._per_turn_on(),
                "running": getattr(server, "speculation", None) if server is not None else None,
                "chosen_by": getattr(server, "speculation_kind", None) if server is not None else None}

    def explicit_drafts(self) -> list[str]:
        """The local models whose llamacpp.local_models entry declares a draft (draft: {type, path}): with
        engines.selector off, the only ones the drafter calibration measures (owner's decision, 2026-12-09)."""
        return [local.name for local in self._local_models.values() if local.draft_type]

    def drafter_candidates(self, explicit_only: bool = False) -> list[str]:
        """The models the drafter calibration looks at: every local model, then the opted-in Ollama models;
        explicit_only: only the local models with a declared draft (the default n-grams alone are never measured)."""
        if explicit_only:
            return self.explicit_drafts()
        return list(dict.fromkeys([*self._local_models, *sorted(self.enabled_models)]))

    async def speculation_of(self, model: str) -> list[str]:
        """The speculation args a start of `model` gets before the drafter rule ([] = none, or no llama-server): what
        the drafter calibration measures with and without."""
        binary = self.binary()
        if not binary:
            return []
        features = await self.features(binary)
        local = self.local_model(model)
        if local is None:
            profile = await self.profile(model)
            local = None if profile.is_moe else self._dense_opt_in(model, profile, None)
        if local is not None and local.name not in self._local_shows and local.name in self._local_models:
            await self.load_local_headers()
        return self._local_speculation(local, features) if local is not None else await self.speculation(features)

    def drafter_status(self, features=None) -> dict:
        """
        Read only (Settings > Models, the live metrics): the rule, its threshold, the running server's choice and, per
        model (each local model, each model measured on this machine), its drafter (the configured draft, why it is
        not used when this build refuses it: local_models.draft_plan; `mode` and `stale` need `features`), the measure
        per kind (speeds, gain, on / off) and when it was taken (engine/llm/speeds/drafter_gain.py view()).
        """
        from engine.llm.backends.llamacpp.local_models import draft_plan
        from engine.llm.speeds import drafter_gain

        threshold, server = drafter_gain.min_gain(self._settings), self._server
        machine = getattr(server, "speed_machine", "") or self._last_machine
        entries = {entry.get("model"): entry for entry in drafter_gain.store_at(self._data_dir).entries()
                   if not machine or entry.get("machine") == machine}
        parallel = int(getattr(self._settings, "parallel", 1) or 1)
        models: dict[str, dict] = {}
        for local in self._local_models.values():
            shown, drafted = self._local_shows.get(local.name), self._draft_shows.get(local.name)
            args = self._local_speculation(local, features) if features is not None else None
            plan = draft_plan(local, features, parallel, shown[1].get("model_info") if shown else None, 0,
                              drafted[1] if drafted else None) if features is not None else None
            models[local.name] = {"draft": local.draft_type or None, "file": local.draft_path or None,
                                  "reason": plan.reason if plan else None,
                                  "mode": mode_of(args) if args is not None else None,
                                  **drafter_gain.view(entries.get(local.name), threshold,
                                                      drafter_gain.drafter_key(args) if args else None)}
        for name, entry in entries.items():
            models.setdefault(name, {"draft": None, "file": None, "reason": None, "mode": entry.get("mode"),
                                     **drafter_gain.view(entry, threshold)})
        running = None if server is None else {
            "model": server.model, "mode": getattr(server, "speculation", None),
            "kind": getattr(server, "speculation_kind", None), "why": getattr(server, "speculation_why", "")}
        return {"rule": self._rule_on(), "min_gain": threshold, "running": running, "models": models}
