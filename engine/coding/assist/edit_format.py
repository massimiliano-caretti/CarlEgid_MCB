"""
Model-adaptive edit format: which edit tools a model gets in coding mode, from its size and its measured failures.

Editing is where small models fail most: an exact old_text they cannot reproduce, a diff whose context drifted.
Two formats:

  block   whole-block editing: replace_symbol (a whole function / class by name), write_file (new and very short files),
          edit_file for short unique fragments. For the smallest models (size class "small", model_profile.py),
          with a short step note at the first coding turn of the chat.
  diff    search/replace + unified diff: edit_file, multi_edit, apply_patch, plus replace_symbol and write_file.
          For medium / large / unknown models.

Measured outcomes override the default once a model has enough samples (EditStats, persisted in
data/edit_stats.json): a model failing search/replace edits often moves to "block"; a small model whose search/replace
edits succeed moves to "diff"; apply_patch is dropped for a model that keeps failing it. An edit_file / multi_edit call
that landed only through the near-match apply (engine/tools/files/near_match.py) is recorded under its own key,
edit_file_near, so the exact-edit counts still measure the model and the rescues can be read apart.

The format is decided ONCE per chat, at its first coding turn (the tool list is sticky: prefix cache), by the tool
selector (engine/agents/tool_choice/tool_selector/). The outcomes are recorded by the agent loop after every edit call.

Text SEARCH/REPLACE edit blocks (agent.text_edit_blocks, engine/agents/loop/edit_blocks.py): for the models the setting
covers (auto = size class small, or measured edit_file failures >= HIGH_FAILURE) the format's note gets one sentence
showing the form; the note is model-specific and sticky per chat, so the prefix stays stable within the chat.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from engine.coding.assist.model_profile import AUTO, ON, SMALL, ModelProfile, mode_setting, setting
from engine.core.service_views import SettingsView
from engine.llm.catalogue.edit_stats import (DEFAULT_MIN_SAMPLES, EDIT_STAT_OUTCOMES, EDIT_STAT_TOOLS,  # noqa: F401
                                              HIGH_FAILURE, LOW_FAILURE, MAX_MODELS, NEAR_MATCH_OUTCOME,
                                              SEARCH_REPLACE, STATS_FILE, WHOLE_BLOCK, EditStats, record_outcome,
                                              stats_for)

logger = logging.getLogger(__name__)

BLOCK = "block"
DIFF = "diff"
# Edit tools of each format, in the order they are offered (the rest of CODING_TOOLS is unchanged)
FORMAT_TOOLS = {
    BLOCK: ("replace_symbol", "write_file", "edit_file"),
    DIFF: ("edit_file", "multi_edit", "apply_patch", "write_file", "replace_symbol"),
}
SMALL_FILE_LINES = 40            # block format: only a file this short may be rewritten whole (was 150: the model wrote
                                 # again hundreds of lines to change a few, and lost it all at one syntax error)

BLOCK_NOTE = (
    "[Editing tip for this model] Prefer whole-block edits: change a whole function, method or class with "
    "replace_symbol (new_code = the complete new definition); use edit_file for a short unique fragment (copy old_text "
    "exactly from read_file); write_file is for new files: never rewrite an existing one over ~{lines} lines with it."
)
# One sentence showing the text edit-block form (agent.text_edit_blocks); alone when the format has no note of its own
EDIT_BLOCK_NOTE = (
    "You may also write an edit as plain text instead of a JSON call: a fenced block opening with ```edit path/to/file, "
    "then <<<<<<< SEARCH, the exact lines to replace, =======, the new lines, >>>>>>> REPLACE, and the closing ```."
)
NOTE_PREFIX = "[Editing tip for this model] "
EDIT_BLOCK_NOTE_ALONE = NOTE_PREFIX + EDIT_BLOCK_NOTE


@dataclass(frozen=True)
class EditFormat:
    name: str
    tools: tuple[str, ...]
    note: str = ""
    reason: str = ""


def choose_format(profile: ModelProfile, stats: EditStats | None = None, settings: Any = None) -> EditFormat:
    """
    The edit format of a model: the default from its size class, overridden by its measured failure rates (enough
    samples only). agent.edit_format: auto (default) | block | diff forces one for every model.
    """
    forced = str(setting(settings, "edit_format", "auto") or "auto").strip().lower()
    min_samples = int(setting(settings, "edit_format_min_samples", DEFAULT_MIN_SAMPLES) or DEFAULT_MIN_SAMPLES)
    name = profile.name
    rate = (lambda tools: stats.failure_rate(name, tools, min_samples)) if stats is not None and name else (lambda tools: None)
    if forced in (BLOCK, DIFF):
        chosen, reason = forced, "agent.edit_format"
    else:
        chosen = BLOCK if profile.size_class == SMALL else DIFF
        reason = f"size class {profile.size_class}"
        search_replace, whole = rate(SEARCH_REPLACE), rate(WHOLE_BLOCK)
        if chosen == DIFF and search_replace is not None and search_replace >= HIGH_FAILURE and (
                whole is None or whole < search_replace):
            chosen, reason = BLOCK, f"search/replace edits failed {search_replace:.0%}"
        elif chosen == BLOCK and search_replace is not None and search_replace <= LOW_FAILURE:
            chosen, reason = DIFF, f"search/replace edits failed only {search_replace:.0%}"
    tools = list(FORMAT_TOOLS[chosen])
    patch_rate = rate(("apply_patch",))
    if "apply_patch" in tools and patch_rate is not None and patch_rate >= HIGH_FAILURE and forced != DIFF:
        tools.remove("apply_patch")
        reason += f"; apply_patch failed {patch_rate:.0%}"
    elif chosen == BLOCK and patch_rate is not None and patch_rate <= LOW_FAILURE:
        tools.append("apply_patch")                       # measured (enabled with find_tools): it works for this model
    note = BLOCK_NOTE.format(lines=SMALL_FILE_LINES) if chosen == BLOCK else ""
    if text_edit_blocks_wanted(profile, stats, settings):
        note = f"{note} {EDIT_BLOCK_NOTE}" if note else EDIT_BLOCK_NOTE_ALONE
    from engine.coding.assist.decode_diet import prompt_note
    diet = prompt_note(profile, settings)                 # agent.decode_diet (off): lean edits, no narration
    if diet:
        note = f"{note} {diet}" if note else f"{NOTE_PREFIX}{diet}"
    return EditFormat(chosen, tuple(tools), note, reason)


def text_edit_blocks_wanted(profile: ModelProfile, stats: EditStats | None = None, settings: Any = None) -> bool:
    """
    agent.text_edit_blocks for a model: on, off, or auto = size class small, or a measured edit_file failure share of at
    least HIGH_FAILURE (enough samples only). Read once per chat with the edit format (the note) and once per turn by
    the recogniser (engine/agents/loop/edit_blocks.py).
    """
    mode = mode_setting(settings, "text_edit_blocks")
    if mode != AUTO:
        return mode == ON
    if profile.size_class == SMALL:
        return True
    if stats is None or not profile.name:
        return False
    min_samples = int(setting(settings, "edit_format_min_samples", DEFAULT_MIN_SAMPLES) or DEFAULT_MIN_SAMPLES)
    rate = stats.failure_rate(profile.name, ("edit_file",), min_samples)
    return rate is not None and rate >= HIGH_FAILURE


def coding_tools(base: tuple[str, ...], edit_format: EditFormat) -> tuple[str, ...]:
    """CODING_TOOLS with its edit tools replaced by the format's (placed where the first edit tool was)."""
    edit_tools = set(EDIT_STAT_TOOLS)
    result: list[str] = []
    inserted = False
    for name in base:
        if name in edit_tools:
            if not inserted:
                result += [tool for tool in edit_format.tools if tool not in result]
                inserted = True
            continue
        result.append(name)
    if not inserted:
        result += [tool for tool in edit_format.tools if tool not in result]
    return tuple(result)


def decide_for_model(services: SettingsView, model: Any) -> EditFormat:
    """The edit format of a ModelInfo-like model with the engine's settings and statistics (never raises)."""
    from engine.coding.assist.model_profile import profile_of

    agent = getattr(getattr(services, "settings", None), "agent", None)
    try:
        edit_format = choose_format(profile_of(model, agent), stats_for(services), agent)
    except Exception as exc:
        logger.warning("Edit format not chosen (default edit tools): %s", exc)
        return EditFormat(DIFF, FORMAT_TOOLS[DIFF], "", "error")
    logger.info("Edit format for %s: %s (%s)", getattr(model, "name", "?"), edit_format.name, edit_format.reason)
    return edit_format
