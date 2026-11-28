"""
The arms of the harness A/B: what solves each task (CarlEgid's coding agent through the engine's chat, or a real
external harness through engine/coding/harnesses), on which model alias, with which tool dialect and which coding
harness profile. An engine arm only adds request fields to the chat turn (model, tool_dialect,
tool_dialect_standard_only, harness): it never reads the dialect code, and the run's traces prove afterwards which
model, which tool set and which harness profile the turn really used (tool_set_of / integrity_problem,
harness_ab_lean.profile_problem), so an engine that ignores a field is caught at the first task, not after 3 hours.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from harness_ab_lean import LEAN, profile_problem

ENGINE, HARNESS = "engine", "harness"
CARLEGID_TOOLS, DUAL_TOOLS, STANDARD_ONLY_TOOLS = "carlegid", "dual", "standard_only"
# The standard tool names of the open harnesses (pi: read bash edit write grep find ls; OpenCode adds glob)
STANDARD_NAMES = frozenset({"read", "bash", "edit", "write", "grep", "find", "ls", "glob"})
CARLEGID_MARKERS = frozenset({"read_file", "run_shell", "edit_file", "write_file"})
BIG_RESIDENCY = "big"                     # the 27B GGUF in CarlEgid's llama-server (every adapter shares its weights)
SMALL_RESIDENCY = "today"                 # the model CarlEgid codes with today (Ollama)


@dataclass(frozen=True)
class Arm:
    name: str                             # A, B, B2, C, D, E, L
    label: str
    kind: str                             # ENGINE | HARNESS
    model: str                            # chat model / /v1 alias ("auto" = CarlEgid's own choice, as today)
    residency: str                        # weights that must be loaded: arms sharing it run back to back
    adapter: str                          # LoRA adapter (same adapter = warm prompt cache between runs)
    harness: str = ""                     # pi | opencode (HARNESS arms)
    dialect: str = "carlegid"             # carlegid | pi | opencode (ENGINE arms)
    standard_only: bool = False
    profile: str = ""                     # coding harness of an ENGINE arm's turn: "" = the engine's agent.harness | lean
    required: bool = True                 # optional arms join only when the budget leaves room (planner)
    probe_model: str = ""                 # the /v1 name the calibration times (default: model)
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def expected_tools(self) -> str:
        if self.kind != ENGINE or self.dialect == "carlegid":
            return CARLEGID_TOOLS
        return STANDARD_ONLY_TOOLS if self.standard_only else DUAL_TOOLS

    def chat_fields(self) -> dict:
        """The chat request's own fields of this arm (the per-request override; nothing global is changed)."""
        fields: dict = {"model": self.model}
        if self.kind == ENGINE and self.dialect != "carlegid":
            fields.update(tool_dialect=self.dialect, tool_dialect_standard_only=self.standard_only)
        if self.kind == ENGINE and self.profile:
            fields["harness"] = self.profile      # ChatBody.harness: this turn's profile only (harness_profile.py)
        return fields


def catalogue(today_model: str = "auto", today_probe: str = "qwen3.5:9b", big: str = "qwen3.8:27b",
              adapters: bool = True) -> dict[str, Arm]:
    """Every arm the runner knows, by name. today_model: arm A's chat model ("auto" = the engine decides).
    adapters=False: B, C, D run on `big` itself, no LoRA (the dual tool system measured on a model without harness
    training, e.g. today's model when the 27B is too slow for the machine)."""
    pi_alias, opencode_alias = (f"{big}-pi", f"{big}-opencode") if adapters else (big, big)
    shared = BIG_RESIDENCY if adapters or big != today_probe else SMALL_RESIDENCY   # one model: no reload between arms
    on = "the pi adapter" if adapters else big
    arms = [
        Arm("A", "CarlEgid today (carlegid tools, current coding model)", ENGINE, today_model, SMALL_RESIDENCY,
            "none", probe_model=today_probe),
        Arm("L", "CarlEgid with its lean coding harness (carlegid tools, current coding model)", ENGINE, today_model,
            SMALL_RESIDENCY, "none", probe_model=today_probe, profile=LEAN),
        Arm("B", f"pure pi harness on {on}", HARNESS, pi_alias, shared, "pi", harness="pi"),
        Arm("C", f"CarlEgid + pi dialect (dual tools) on {on}", ENGINE, pi_alias, shared, "pi",
            dialect="pi"),
        Arm("D", f"CarlEgid + pi dialect, standard tools only, on {on}", ENGINE, pi_alias, shared,
            "pi", dialect="pi", standard_only=True),
        Arm("E", "CarlEgid carlegid tools on the 27B super adapter (model vs interface)", ENGINE, big, shared,
            "super", required=False),
        Arm("B2", "pure OpenCode harness on the opencode adapter", HARNESS, opencode_alias, shared, "opencode",
            harness="opencode", required=False),
    ]
    return {arm.name: arm for arm in arms}


def select(names: list[str], **kwargs) -> list[Arm]:
    known = catalogue(**kwargs)
    unknown = [name for name in names if name not in known]
    if unknown:
        raise ValueError(f"unknown arm(s): {', '.join(unknown)} (known: {', '.join(known)})")
    return [known[name] for name in names]


# --------------------------------------------------------------------------- #
# What the traces say the turn used
# --------------------------------------------------------------------------- #

def tool_set_of(names: set[str]) -> str:
    """CARLEGID_TOOLS / DUAL_TOOLS / STANDARD_ONLY_TOOLS from the tool names a model request offered."""
    if not names or not names & STANDARD_NAMES:
        return CARLEGID_TOOLS
    return STANDARD_ONLY_TOOLS if names <= STANDARD_NAMES else DUAL_TOOLS


def integrity_problem(arm: Arm, models: set[str], tool_names: set[str], profile: str | None = None) -> str:
    """"" when the traced requests match the arm; else why the row does not measure the arm. profile: the harness
    profile the turn's run record says it ran (harness_ab_lean.run_profile; None = not recorded)."""
    if arm.kind != ENGINE:
        return ""
    if not models:
        return "no traced model request (the turn's traces are missing)"
    if arm.model != "auto" and arm.model not in models:
        return f"the turn ran on {', '.join(sorted(models))}, not {arm.model}"
    seen = tool_set_of(tool_names)
    if seen != arm.expected_tools:
        return f"the model was offered {seen} tools, the arm needs {arm.expected_tools} (tool_dialect not applied?)"
    return profile_problem(arm.profile, profile, tool_names) if arm.profile else ""
