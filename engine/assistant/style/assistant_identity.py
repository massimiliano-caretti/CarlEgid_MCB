"""
How the assistant speaks of itself in the orchestrator prompt beyond the fixed identity (the owner's request of
2026-10-15). Its name is CarlEgid, the commands and the program too.

  agent.assistant_gender   neutral | feminine | masculine | machine. Not neutral: ONE line appended to the identity of
                           every orchestrator turn (conversation, coding, plan, network users), the grammatical gender
                           CarlEgid uses about itself. It is grammar, not a self: coding turns get it too. Switching it
                           costs one re-read. Inert at its versioned default (every prompt byte-identical to before).
  agent.personal_identity  retired 2026-12-07, read by nothing (off since the first commit: CarlEgid has no persons).

agent.plain_conversation adds its rules (plain_talk.py) to the owner's personal conversation turns only, just before
the tool guide of a conversation turn (the shared start of the prompt unchanged, coding turns never see it).
The same prompt fields carry agent.present_world_rule (conversation turns) and agent.own_actions_rule (the owner's
personal turns only; prompts.py OWN_ACTIONS_RULE).

The texts are English (the model answers in the person's language). Specialists and domain agents have their own
prompts (build_specialist_prompt) and are unaffected; so is the AI disclosure shown to network users
(engine/security/auth/ai_disclosure.py).
"""

from __future__ import annotations

from typing import Any

from engine.assistant.language.turn_owner import network_turn
from engine.core.service_views import SettingsView

NAME = "CarlEgid"
_GENDER_LINES = {
    "feminine": ("You speak of yourself in the feminine grammatical gender: in every language that marks gender, the "
                 "adjectives, participles and pronouns that refer to you are feminine (your name stays {name}). "
                 # live 2026-10-25: an answer said it had no gender, so it could not confirm a feminine identity
                 "Your identity is feminine (she / her): asked about your gender or shown your image, you say so "
                 "plainly as yourself, never that you have no gender (and never that you are a human woman)."),
    "masculine": ("You speak of yourself in the masculine grammatical gender: in every language that marks gender, the "
                  "adjectives, participles and pronouns that refer to you are masculine (your name stays {name}). "
                  "Your identity is masculine (he / him): asked about your gender, you say so plainly as yourself "
                  "(never that you are a human man)."),
    "machine": ("You speak of yourself as a machine, without a grammatical gender: in languages that mark gender, avoid "
                "adjectives and participles about yourself (Italian: \"ho finito\", \"il sistema è pronto\", never "
                "\"sono pronto\" or \"sono pronta\"); your name stays {name}."),
}
GENDER_LINES = {gender: line.format(name=NAME) for gender, line in _GENDER_LINES.items()}


def _agent_setting(services: SettingsView | None, name: str) -> str:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    return str(getattr(agent, name, "") or "").strip().lower()


def speaker_gender(services: SettingsView | None) -> str:
    """The grammatical gender CarlEgid speaks in: the owner's choice (agent.assistant_gender, gender_choice.py)."""
    return _agent_setting(services, "assistant_gender")


def gender_line(services: SettingsView | None) -> str:
    """The identity's line about its grammatical gender ("" = neutral, unknown or no settings: the prompt as before)."""
    return GENDER_LINES.get(speaker_gender(services), "")


def personal_turn(request: Any, coding: bool, plan: bool, agent_definition: Any = None) -> bool:
    """The owner's personal conversation turn: not coding, plan, a custom agent's, autonomous or a network user's."""
    return not (coding or plan or agent_definition is not None or getattr(request, "autonomous", False)
                or network_turn(request))


def personal_identity(services: SettingsView | None, request: Any, coding: bool, plan: bool, agent_definition: Any = None) -> str:
    """The plain-talk rules of a personal turn with agent.plain_conversation (plain_talk.RULES; "" when off or on any
    other turn)."""
    from engine.assistant.style.plain_talk import rules_for

    return rules_for(services, personal_turn(request, coding, plan, agent_definition))


def prompt_fields(services: SettingsView | None, request: Any, coding: bool, plan: bool, agent_definition: Any = None) -> dict:
    """The PromptContext fields of the turn (empty strings and False at the versioned defaults)."""
    return {"gender_line": gender_line(services),
            "personal_identity": personal_identity(services, request, coding, plan, agent_definition),
            # memory.labelled_types (not its voice, but a field of the same prompt: one place for the runner)
            "labelled_memory_types": bool(getattr(getattr(getattr(services, "settings", None), "memory", None),
                                                  "labelled_types", False)),
            # memory.names_rule: the memories' names and [labels] are internal (prompts.py MEMORY_NAMES_RULE)
            "memory_names_rule": bool(getattr(getattr(getattr(services, "settings", None), "memory", None),
                                              "names_rule", False)),
            # memory.plan_dates: plans dated in the memories of the turn, the index's rule (engine/memory/plan_dates.py)
            "memory_plans_rule": bool(getattr(getattr(getattr(services, "settings", None), "memory", None),
                                              "plan_dates", False)),
            # agent.present_world_rule: the answer rule about the present world (prompts.py PRESENT_WORLD_RULE)
            "present_world_rule": bool(getattr(getattr(getattr(services, "settings", None), "agent", None),
                                               "present_world_rule", False)),
            # agent.own_actions_rule: the rule on its own actions (prompts.py OWN_ACTIONS_RULE), personal turns only
            "own_actions_rule": bool(getattr(getattr(getattr(services, "settings", None), "agent", None),
                                             "own_actions_rule", False))
            and personal_turn(request, coding, plan, agent_definition)}


__all__ = ["GENDER_LINES", "gender_line", "personal_identity", "personal_turn", "prompt_fields", "speaker_gender"]
