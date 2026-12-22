"""
DESK-10: the Desktop mode's voice, one controller per chat (the microphone control next to the Desktop chip, or an
audio file). Behind desktop_agent.voice (off by default) AND desktop_agent.enabled, the local owner only, in a chat
with the chip on (engine/api/routes/system/desktop_capture.py checks all of it). Never imported at start-up.

  onset       the owner starts talking (push-to-talk pressed, or the energy in continuous mode): barge-in. CarlEgid's
              voice is silenced (the browser stops it), and while the chat's turn runs its desktop actions are PAUSED
              (voice_hold.py: no step sends input until the utterance is understood). Measured: the hold in place
              (hold_ms) and the last input in flight ended (quiet_ms)
  partials    shown live; observation and preparation only (the instant command they name, as a hint): never an
              effect, nothing reaches the desktop before the utterance's end (voice_words.partial_view)
  final       decided locally, no model:
                stop      "fermati", "stop", "basta": the desktop's priority stop (stop.py, source "voice": inputs
                          released, the owner resumes by switching the chip on again) and the turn stopped
                resume    "continua": the paused actions go on (their targets identified again)
                hold      "aspetta", "un attimo": they stay paused
                noise / echo   nothing understood, or CarlEgid's own voice heard back: the pause ends, nothing else
                goal      anything else is the owner's new message. While a turn runs it is a change of goal: the old
                          plan is superseded (every waiting or later step of it refused), its turn stopped, and only
                          once it has ended does the new goal go out. A correction ("apri il documento... anzi quello
                          di ieri") goes whole to the model; an instant command it names ("scorri in basso, anzi in
                          alto") runs without one (DESK-09) once the browser sends it as the owner's message
  reply       the browser reads the answer aloud while it is written (voice_output.js, the existing Piper path) unless
              muted (desktop_agent.voice_reply)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from engine.tools.desktop import instant_grammar, roles, voice_hold, voice_words
from engine.tools.desktop.voice_stream import Recogniser, Timing

logger = logging.getLogger(__name__)

TURN_END_S = 10.0                        # the old turn must have ended this soon after a change of goal
BARGE_INS: deque = deque(maxlen=200)     # the last barge-ins' timings (ms), for the bench and the tests
UTTERANCES: deque = deque(maxlen=200)    # the last utterances' decisions and timings
SPOKEN_KEPT = 4                          # CarlEgid's last spoken sentences kept to recognise its echo


def switched_on(settings) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, "voice", False) is True


@dataclass
class Decision:
    kind: str                            # stop | resume | hold | noise | echo | goal
    text: str = ""                       # goal: the owner's message to send
    instant: bool = False
    corrected: bool = False
    invalidated: bool = False            # a running turn's plan was superseded for it

    def as_dict(self) -> dict:
        return {"decision": self.kind, "text": self.text, "instant": self.instant, "corrected": self.corrected,
                "invalidated": self.invalidated}


def _opens_one(text: str) -> bool:
    """A corrected "apri ..." is an instant command only when exactly one app, folder or site has that name (a
    read: resolving the target is preparation, never an effect); "apri quello di ieri" goes to the model whole."""
    command = instant_grammar.parse(text)
    if command is None or command.kind != "open":
        return command is not None
    from engine.tools.desktop import instant

    return instant.what_opens(command) is not None


class VoiceChat:
    def __init__(self, settings, runner, chat_id: str, emit: Callable[[dict], Awaitable[None]], *,
                 language: str | None = None):
        self.settings, self.runner, self.chat, self.emit, self.language = settings, runner, chat_id, emit, language
        self.muted = False
        self.speaking = False
        self.spoken: deque[str] = deque(maxlen=SPOKEN_KEPT)
        self.paused_by_voice = False
        self.partials: list[tuple[float, str]] = []      # (monotonic, text) of the current utterance (tests)
        self.finals: list[tuple[float, Decision]] = []
        self._quiet: asyncio.Task | None = None
        self.advisors = roles.advisors(settings)          # DESK-12: the speech role's model (none: the rules)
        _listening(True)

    # ---- the recogniser for this chat
    def recogniser(self, transcribe, mode: str, offline: bool = False) -> Recogniser:
        section = self.settings.desktop_agent
        return Recogniser(transcribe, mode=mode, language=self.language, offline=offline,
                          partial_ms=float(getattr(section, "voice_partial_ms", 400) or 400),
                          endpoint_ms=float(getattr(section, "voice_endpoint_ms", 600) or 600),
                          on_onset=self.onset, on_partial=self.partial, on_final=self.final)

    def busy(self) -> bool:
        try:
            return bool(self.runner is not None and self.runner.is_busy(self.chat))
        except Exception:                                # no runner state: nothing to pause
            return False

    # ---- barge-in
    async def onset(self, source: str) -> None:
        began_ns = time.monotonic_ns()
        self.partials = []
        if self.muted:
            return
        busy = self.busy()
        record: dict[str, Any] = {"source": source, "busy": busy, "speaking": self.speaking}
        if busy and voice_hold.state(self.chat) != voice_hold.SUPERSEDED:
            voice_hold.pause(self.chat, f"the owner is talking ({source})")
            self.paused_by_voice = True
            record["hold_ms"] = round((time.monotonic_ns() - began_ns) / 1e6, 3)
            record["in_flight"] = voice_hold.inputs_in_flight(self.chat)
        if self.speaking:
            self.speaking = False
        await self.emit({"event": "speech_start", "source": source, "busy": busy, "silence_voice": True,
                         "paused": bool(record.get("hold_ms") is not None)})
        if record.get("hold_ms") is not None:
            self._quiet = asyncio.ensure_future(self._quiesced(began_ns, record))
        else:
            BARGE_INS.append(record)

    async def _quiesced(self, began_ns: int, record: dict) -> None:
        record["quiet_ms"] = await voice_hold.quiesce(self.chat, began_ns)
        BARGE_INS.append(record)
        await self.emit({"event": "paused", "hold_ms": record["hold_ms"], "quiet_ms": record["quiet_ms"]})

    # ---- partials: shown and prepared, never acted on
    async def partial(self, text: str) -> None:
        self.partials.append((time.monotonic(), text))
        if self.muted:
            return
        view = voice_words.partial_view(text, instant_grammar.parse)
        await self.emit({"event": "partial", "text": text, "command": view.command, "control": view.control,
                         "correction": view.correction})

    # ---- the end of the utterance
    async def decide(self, text: str) -> Decision:
        if voice_words.is_noise(text):
            return Decision(voice_words.NOISE)
        if voice_words.is_echo(text, list(self.spoken)):
            return Decision(voice_words.ECHO)
        word = voice_words.control(text)
        if word:
            return Decision(word)
        goal = voice_words.goal(text, instant_grammar.parse)
        if self.advisors.speech is not None:              # DESK-12: a respelled first word the rules then accept
            goal = await voice_words.model_respelling(text, goal, self.advisors.speech, instant_grammar.parse)
        if goal.corrected and goal.instant and not await asyncio.to_thread(_opens_one, goal.text):
            return Decision(voice_words.GOAL, " ".join(text.split()), False, True)   # the model reads it whole
        return Decision(voice_words.GOAL, goal.text, goal.instant, goal.corrected)

    async def final(self, text: str, timing: Timing) -> Decision:
        if self.muted:
            decision = Decision(voice_words.NOISE)
        else:
            decision = await self.decide(text)
        if self._quiet is not None:
            await asyncio.shield(self._quiet)
            self._quiet = None
        paused = voice_hold.state(self.chat) == voice_hold.PAUSED
        extra: dict[str, Any] = {}
        busy = self.busy()
        self._journal({"decision": decision.kind, "instant": decision.instant, "corrected": decision.corrected,
                       "busy": busy, **timing.as_dict()})          # while the turn's session still runs
        if decision.kind == voice_words.STOP:
            extra = await self._stop(busy)
        elif decision.kind == voice_words.RESUME and paused:
            voice_hold.resume(self.chat, "the owner said to go on")
        elif decision.kind == voice_words.RESUME:
            decision = Decision(voice_words.GOAL, text.strip(), False, False)      # "continua" to the model
        elif decision.kind == voice_words.HOLD and busy:
            if not paused:
                voice_hold.pause(self.chat, "the owner said to wait")
        elif decision.kind in (voice_words.NOISE, voice_words.ECHO, voice_words.HOLD):
            if paused and decision.kind != voice_words.HOLD:
                voice_hold.resume(self.chat, f"nothing to do ({decision.kind})")
        if decision.kind == voice_words.GOAL:
            decision.invalidated = await self._supersede(busy)
        self.paused_by_voice = voice_hold.state(self.chat) == voice_hold.PAUSED
        self.finals.append((time.monotonic(), decision))
        record = {"decision": decision.kind, "instant": decision.instant, "corrected": decision.corrected,
                  "invalidated": decision.invalidated, "ended": timing.ended, **timing.as_dict()}
        UTTERANCES.append(record)
        await self.emit({"event": "final", "heard": text, **decision.as_dict(), **extra,
                         "timing": timing.as_dict(), "paused": self.paused_by_voice})
        return decision

    async def _stop(self, busy: bool) -> dict:
        """The priority stop (no model): the desktop's switch, then the turn; the hold cleared."""
        from engine.tools.desktop import session as desk

        began = time.monotonic()
        record = desk.stop_chat(self.chat, "voice")
        stopped = self.runner.stop(self.chat) if busy and self.runner is not None else False
        voice_hold.clear(self.chat, "stopped by voice")
        return {"stop": record, "turn_stopped": stopped, "stop_ms": round((time.monotonic() - began) * 1000, 3)}

    async def _supersede(self, busy: bool) -> bool:
        """A new goal while the turn runs: the old plan dropped (no step of it is sent), the turn stopped and waited
        for; the new goal goes out only after. False: there was nothing running."""
        if not busy:
            if voice_hold.state(self.chat) != voice_hold.RUNNING:
                voice_hold.clear(self.chat, "no turn runs")
            return False
        voice_hold.supersede(self.chat, "the owner gave a new goal by voice")
        self.runner.stop(self.chat)
        deadline = time.monotonic() + TURN_END_S
        while self.busy() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        if self.busy():
            logger.warning("Desktop voice: the old turn has not ended %s s after a new goal", TURN_END_S)
            return True                                  # still superseded: none of its steps can run
        voice_hold.clear(self.chat, "the old turn ended: the new goal may run")
        return True

    def _journal(self, record: dict) -> None:
        import sys

        desk = sys.modules.get("engine.tools.desktop.session")
        session = getattr(desk, "_SESSIONS", {}).get(self.chat) if desk is not None else None
        if session is not None and getattr(session, "state", "") == "active":
            try:                                         # never the words: the decision and the times only
                session.journal.write("voice_utterance", False, **{key: value for key, value in record.items()
                                                                   if key not in ("ended", "stt_ms")})
            except Exception:
                pass

    # ---- the browser's own signals
    async def mute(self, on: bool) -> None:
        self.muted = bool(on)
        _listening(not self.muted)
        if self.muted:
            self.speaking = False
            if voice_hold.state(self.chat) == voice_hold.PAUSED and self.paused_by_voice:
                voice_hold.resume(self.chat, "muted")
                self.paused_by_voice = False
        await self.emit({"event": "muted", "on": self.muted})

    def said(self, text: str) -> None:
        """CarlEgid's voice is saying this (its echo is never the owner)."""
        if text:
            self.spoken.append(str(text)[:2000])
            self.speaking = True

    def said_end(self) -> None:
        self.speaking = False

    async def resume(self) -> None:
        """The interface's Riprendi while paused."""
        if voice_hold.state(self.chat) == voice_hold.PAUSED:
            voice_hold.resume(self.chat, "resumed by the owner")
        self.paused_by_voice = False
        await self.emit({"event": "resumed"})

    def close(self) -> None:
        _listening(False)
        if voice_hold.state(self.chat) == voice_hold.PAUSED and self.paused_by_voice:
            voice_hold.resume(self.chat, "the microphone was closed")
        if self._quiet is not None and not self._quiet.done():
            self._quiet.cancel()


def _listening(on: bool) -> None:
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: "listening" always in view
    if ink is not None:
        ink.set_listening(on)


__all__ = ["BARGE_INS", "Decision", "UTTERANCES", "VoiceChat", "switched_on"]
