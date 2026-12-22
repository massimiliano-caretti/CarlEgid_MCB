"""
DESK-12: the desktop agent's roles as explicit seams (the DeskDive split: Speech / Brain / Decide / Motor / Verify).
Only the Brain needs a model; every other role is rules by default, so the whole task set runs with ONE model (the
chat's own) and on the CPU. Pure: no I/O, imported by the desktop modules that hold a seam (session.py,
plan_desktop.py, voice_control.py), never at start-up.

  speech   voice_words.py + the local speech-to-text (speech.*): stop / resume / hold / noise / echo, the correction,
           the recogniser's known mishearings                                  seam: voice_control.decide
  brain    the chat's main model writing the ```desk plan (plan_turn.py) or calling the desktop tools; its runtime is
           the chat's (Ollama, llama.cpp, vLLM, Strata: the engine selector). Never assigned here
  decide   the risk (gate.py, before every step), "done?" (plan_desktop.check: the program's checker and the expect
           lines that CHANGED), "stale?" (session._stale: the target identified again before the input; rules only,
           no model may overrule an identity)                         seams: session._run_step, DesktopDriver.check
  motor    target selection (targets.py: by label, the pixel's element, the focus; none or several stop the plan)
                                                                                     seam: DesktopDriver.prepare
  verify   each step's effect (the executor's own read-back, the step's -> change)        seam: DesktopDriver.run

Advisors holds each role's optional extra model (role_models.py, behind desktop_agent.role_models, OFF): an async
callable, None = the role's rules (the default, byte-identical to the code before DESK-12). An advisor may only make a
decision STRICTER (a risk raised to the owner's card, a "done" vetoed, a step's effect denied), or choose among the
candidates the rules found (motor), or respell a heard first word that the rules then must accept (speech); its
timeout or failure falls back at once to the rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

SPEECH, BRAIN, DECIDE, MOTOR, VERIFY = "speech", "brain", "decide", "motor", "verify"
ROLES = (SPEECH, BRAIN, DECIDE, MOTOR, VERIFY)
RULES, MAIN = "rules", "main"                     # the default runtimes: CarlEgid's rules, the chat's own model
RUNTIMES = ("ollama", "llamacpp", "vllm", "strata")


@dataclass(frozen=True)
class Role:
    name: str
    label: str                                    # the DeskDive name
    does: str
    rules: tuple[str, ...]                        # the modules that implement it without a model
    default: str                                  # RULES | MAIN
    seam: str                                     # where its advisor is asked


TABLE: dict[str, Role] = {
    SPEECH: Role(SPEECH, "DeskDive Speech", "the spoken words: stop, resume, hold, noise, echo, a correction",
                 ("voice_words", "voice_endpoint", "speech.stt_*"), RULES, "voice_control.decide"),
    BRAIN: Role(BRAIN, "DeskDive Brain", "the plan: the chat's model writes the steps", ("plan_steps",), MAIN,
                "plan_turn.Relay"),
    DECIDE: Role(DECIDE, "DeskDive Decide", "the risk of a step, whether the task is done, whether a target is stale",
                 ("gate", "plan_desktop.check", "session._stale"), RULES, "session._run_step, DesktopDriver.check"),
    MOTOR: Role(MOTOR, "DeskDive Motor", "which element a step acts on", ("targets",), RULES,
                "DesktopDriver.prepare"),
    VERIFY: Role(VERIFY, "DeskDive Verify", "whether a step had its effect", ("actions", "plan_run"), RULES,
                 "DesktopDriver.run"),
}


@dataclass(frozen=True)
class Advisors:
    """Each role's optional extra model as an async callable; None = the role's rules (the default)."""

    speech: Callable[[str, str], Awaitable[str]] | None = None
    # (heard first word, the rest) -> the respelled first word ("" = none); voice_words.model_respelling decides
    risk: Callable[[Any, Any, str], Awaitable[Any]] | None = None
    # (action, the gate's decision, the goal) -> a decision at least as strict
    done: Callable[[str, str, list[str]], Awaitable[tuple[bool, str]]] | None = None
    # (goal, the rules' evidence, the texts shown) -> (agrees, why): asked only when the rules say done
    target: Callable[[str, str, list[str]], Awaitable[int | None]] | None = None
    # (the step's words, goal, the candidates described) -> the chosen index, None = cannot tell
    step: Callable[[str, list[str], list[str]], Awaitable[tuple[bool, str]]] | None = None
    # (the step's words, texts that appeared, texts that went) -> (effect seen, why): asked when nothing confirmed it

    def any(self) -> bool:
        return any(getattr(self, name) is not None for name in ("speech", "risk", "done", "target", "step"))


RULES_ONLY = Advisors()


def switched_on(settings) -> bool:
    section = getattr(settings, "desktop_agent", None)
    return getattr(section, "enabled", False) is True and getattr(section, "role_models", False) is True


def advisors(settings) -> Advisors:
    """The roles' advisors for a session: the rules only unless desktop_agent.role_models is on (then role_models.py
    admits each assigned model only on a DESK-BENCH record of its gain; refused ones stay rules)."""
    if not switched_on(settings):
        return RULES_ONLY
    from engine.tools.desktop import role_models

    return role_models.advisors(settings)


def assignment(settings) -> dict[str, str]:
    """role -> its runtime as configured: "rules" / "main" by default, "<runtime>:<model>" where the owner assigned
    one (shown only while desktop_agent.role_models is on; the Brain is always the chat's model)."""
    found = {name: role.default for name, role in TABLE.items()}
    if not switched_on(settings):
        return found
    configured = getattr(settings.desktop_agent, "roles", None) or {}
    for name, spec in configured.items():
        if name in found and name != BRAIN and str(spec or "").strip():
            found[name] = str(spec).strip()
    return found


__all__ = ["Advisors", "BRAIN", "DECIDE", "MAIN", "MOTOR", "ROLES", "RULES", "RULES_ONLY", "RUNTIMES", "SPEECH",
           "TABLE", "VERIFY", "advisors", "assignment", "switched_on"]
