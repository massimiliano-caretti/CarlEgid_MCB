"""
Fast apply: a small local "apply model" merges an edit the exact tools could not place (Cursor apply / Morph pattern).

When it runs (inside the edit tools, after their permission, read-before-edit and format checks), only with
agent.edit_matching tolerant (engine/tools/files/edit_match.py; exact, the default, never asks it: a miss or a sketch
is an error):
  - edit_file / multi_edit: old_text not found in the file (the model remembered the fragment slightly wrong)
  - apply_patch (one existing file): a hunk does not match the file
  - write_file / replace_symbol: the content is a "lazy" sketch ("# ... existing code ..." placeholders standing
    for unchanged code). Without an apply model such content is REFUSED (writing it would truncate the file).

The apply model gets the original file + the intended edit and returns the complete updated file. The result is
validated before anything is written (validate_merge): something changed, no placeholder left, every added line comes
from the intended edit, every removed line is explained by it (or bounded for a sketch), no large unrelated deletion.
The edit tool then writes it through its normal path (syntax guard, restore point, atomic write, diagnostics). On any
doubt the tool returns its normal error message.

Model (agent.apply_model): auto = an installed small coder model that is already loaded or fits next to the loaded
models without evicting them (engine/llm/residency/residency.py), never the turn's own model, never pulled; <name> = that model
when installed and not evicting; off = never. agent.apply_model_general lets a general (not coder-tuned) small instruct
model serve too, after the coder models: the safety rests on validate_merge, not on the model.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_OFF = "auto", "off"
DEFAULT_MAX_LINES = 800              # longer files are not merged (the model rewrites the whole file)
DEFAULT_TIMEOUT_S = 90.0
CHARS_PER_TOKEN = 3.0                # conservative estimate for code
CONTEXT_MARGIN_TOKENS = 768
MIN_CONTEXT = 4096
FUZZY_LINE_RATIO = 0.85              # an added / removed line is "explained" by a similar line of the edit
FUZZY_MIN_CHARS = 24                 # shorter lines must match exactly (spacing ignored): "x += 1" vs "x = 0"
UNEXPLAINED_SHARE = 0.1              # ... a few unexplained lines are tolerated (formatting, a blank comment)
MAX_SHARE_OF_MAIN = 0.5            # an apply model is at most half the size of the turn's model
EMBEDDING_HINTS = ("embed", "bge", "minilm", "e5-", "rerank")
PROSE_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".rst", ".adoc", ".org", ".tex", ".csv", ".log"})

COMMENT_PREFIX = r"(?:#+|//+|/\*+|<!--|--|;+|\*|\{/\*|%)"
ELLIPSIS = r"(?:\.\.\.+|…)"
LAZY_WORDS = (r"(?:existing|unchanged|rest\s+of|remaining|remains?|same|previous|original|other|omitted|as\s+before|"
              r"stays?)")
CODE_WORDS = r"(?:code|file|implementation|methods?|functions?|class|module|body|lines?|logic|content|imports?|tests?)"
# "# ... existing code ...", "// ... rest of the file unchanged", "/* ... */", "<!-- ... -->", "# (unchanged)"
LAZY_WITH_ELLIPSIS = re.compile(rf"^\s*{COMMENT_PREFIX}\s*[\(\[]?\s*{ELLIPSIS}\s*(?:[\)\]]\s*)?(?:\*/\}}|\*/|-->)?\s*$"
                                rf"|^\s*{COMMENT_PREFIX}.*{ELLIPSIS}.*\b{LAZY_WORDS}\b"
                                rf"|^\s*{COMMENT_PREFIX}.*\b{LAZY_WORDS}\b.*{ELLIPSIS}", re.IGNORECASE)
LAZY_PHRASE = re.compile(rf"^\s*{COMMENT_PREFIX}\s*[\(\[]?\s*(?:the\s+)?(?:rest\s+of\s+(?:the\s+)?{CODE_WORDS}|"
                         rf"(?:existing|remaining|other|previous|original)\s+{CODE_WORDS})\b.*"
                         rf"(?:unchanged|same|as\s+before|here|omitted|stays?|remains?|kept|goes\s+here)",
                         re.IGNORECASE)
MAX_MARKER_CHARS = 120
FENCE_BLOCK = re.compile(r"```[^\n`]*\n(.*?)\n?```", re.DOTALL)

APPLY_PROMPT = """You merge an edit into a source file. Output the COMPLETE updated file inside ONE ``` code block and
nothing else.
Rules:
- Apply exactly the intended edit. Every other line stays byte-for-byte as in the original (indentation, comments,
  blank lines, order).
- Placeholder comments such as "... existing code ..." stand for the original lines at that place: write those
  original lines, never the placeholder.
- Do not add, fix, reformat or remove anything else. No explanations.

ORIGINAL FILE ({name}):
```
{original}
```

INTENDED EDIT:
{edit}"""


@dataclass
class ApplyRequest:
    """What the apply model must do: `edit` is the instruction text; new/old lines are used to validate the result."""
    edit: str
    new_text: str                    # lines the edit may add (new_text, sketch, '+' and context lines of a hunk)
    old_text: str | None = None      # lines the edit may remove; None = a sketch (removals bounded instead)
    kind: str = "edit"               # edit | patch | sketch (logs and messages)
    required_text: str | None = None # lines that must be in the result when new to the file (default: new_text)


# --------------------------------------------------------------------------- #
# Lazy markers
# --------------------------------------------------------------------------- #

def is_lazy_marker(line: str) -> bool:
    text = line.strip()
    if not text or len(text) > MAX_MARKER_CHARS:
        return False
    return bool(LAZY_WITH_ELLIPSIS.search(text) or LAZY_PHRASE.search(text))


def find_lazy_markers(content: str, original: str | None = None, path: Path | str | None = None) -> list[tuple[int, str]]:
    """
    (line number, line) of the placeholder lines of `content` that stand for omitted code. Lines already present in
    the original are real comments, not placeholders. Prose files (Markdown, text) are never checked.
    """
    if path is not None and Path(str(path)).suffix.lower() in PROSE_SUFFIXES:
        return []
    existing = {line.strip() for line in (original or "").splitlines()}
    return [(number, line.strip()) for number, line in enumerate(content.splitlines(), 1)
            if is_lazy_marker(line) and line.strip() not in existing]


def lazy_refusal(markers: list[tuple[int, str]], tool: str) -> str:
    """Error for the model when a sketch cannot be merged (text for the model: not translated)."""
    shown = "; ".join(f"line {number}: {text!r}" for number, text in markers[:3])
    advice = ("write the complete definition" if tool == "replace_symbol" else
              "write the complete content of the file, or change only the needed part with edit_file / replace_symbol")
    return (f"the content contains placeholder lines standing for omitted code ({shown}); writing it would delete that "
            f"code. Nothing was written: {advice}.")


# --------------------------------------------------------------------------- #
# Validation of a merge
# --------------------------------------------------------------------------- #

def _significant(lines: list[str]) -> list[str]:
    return [line.strip() for line in lines if line.strip()]


def _squeezed(line: str) -> str:
    return re.sub(r"\s+", "", line)


def _explained(line: str, pool: set[str], pool_list: list[str]) -> bool:
    """The line is in the pool (spacing ignored) or, for a line long enough to compare, very similar to one of it."""
    if _squeezed(line) in pool:
        return True
    if len(line) < FUZZY_MIN_CHARS:
        return False
    return any(difflib.SequenceMatcher(None, line, other, autojunk=False).ratio() >= FUZZY_LINE_RATIO
               for other in pool_list if abs(len(other) - len(line)) <= max(8, len(line) // 3))


def validate_merge(original: str, merged: str, request: ApplyRequest, path: Path | str | None = None) -> str | None:
    """Why the merged file must not be written (None = it looks like exactly the intended edit)."""
    if not merged.strip():
        return "empty result"
    if merged == original:
        return "no change"
    leftover = find_lazy_markers(merged, original)
    if leftover:
        return f"placeholder left at line {leftover[0][0]}"
    before_lines, after_lines = original.splitlines(), merged.splitlines()
    matcher = difflib.SequenceMatcher(None, before_lines, after_lines, autojunk=False)
    added: list[str] = []
    removed: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            removed += before_lines[i1:i2]
            added += after_lines[j1:j2]
    added_sig, removed_sig = _significant(added), _significant(removed)
    # Lines that only moved inside a replaced block (same text removed and added) are not changes
    common = set(added_sig) & set(removed_sig)
    added_sig = [line for line in added_sig if line not in common]
    removed_sig = [line for line in removed_sig if line not in common]
    new_pool_list = _significant(request.new_text.splitlines())
    new_pool = {_squeezed(line) for line in new_pool_list}
    unexplained = [line for line in added_sig if not _explained(line, new_pool, new_pool_list)]
    if len(unexplained) > int(len(added_sig) * UNEXPLAINED_SHARE):
        return f"{len(unexplained)} added lines are not in the edit (e.g. {unexplained[0][:80]!r})"
    # The intended new lines must be in the result (a merge that dropped the edit is no merge)
    original_squeezed = {_squeezed(line) for line in _significant(before_lines)}
    merged_squeezed = {_squeezed(line) for line in _significant(after_lines)}
    required = (_significant(request.required_text.splitlines()) if request.required_text is not None
                else new_pool_list)
    intended = [line for line in required if _squeezed(line) not in original_squeezed and not is_lazy_marker(line)]
    missing = [line for line in intended if _squeezed(line) not in merged_squeezed]
    if len(missing) > int(len(intended) * UNEXPLAINED_SHARE):
        return f"{len(missing)} lines of the edit are not in the result (e.g. {missing[0][:80]!r})"
    if request.old_text is not None:
        old_pool_list = _significant(request.old_text.splitlines())
        old_pool = {_squeezed(line) for line in old_pool_list}
        stray = [line for line in removed_sig if not _explained(line, old_pool, old_pool_list)]
        if len(stray) > int(len(removed_sig) * UNEXPLAINED_SHARE):
            return f"{len(stray)} removed lines are not part of the edit (e.g. {stray[0][:80]!r})"
    else:
        # A sketch: the removed lines are those its new lines replace (bounded), never a whole unrelated part
        limit = max(5, 2 * len(intended) + 3)
        if len(removed_sig) > limit:
            return f"{len(removed_sig)} original lines removed, the sketch explains at most {limit}"
    if len(_significant(after_lines)) < 0.5 * len(_significant(before_lines)) and len(removed_sig) > 10:
        return "the result lost more than half of the file"
    return None


def extract_file(reply: str, original: str) -> str:
    """The file from the apply model's reply: the longest fenced block (or the whole reply), original final newline."""
    blocks = FENCE_BLOCK.findall(reply or "")
    text = max(blocks, key=len) if blocks else (reply or "").strip("\n")
    if blocks == [] and text.lstrip().startswith("```"):
        text = text.lstrip()[3:].split("\n", 1)[-1]
    text = text.rstrip("\n")
    return text + "\n" if original.endswith("\n") else text


# --------------------------------------------------------------------------- #
# Model choice
# --------------------------------------------------------------------------- #

def _setting(services: SettingsView, name: str, default: Any) -> Any:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    value = getattr(agent, name, default)
    return default if value is None else value


def mode_of(services: SettingsView) -> str:
    return str(_setting(services, "apply_model", MODE_AUTO) or MODE_AUTO).strip()


@dataclass
class ApplyModel:
    name: str
    options: dict
    loaded: bool


async def _candidates(services: ModelAccess, main_model: str) -> list:
    from engine.coding.assist.model_profile import SMALL, profile_of

    try:
        models = await services.models.list_models()
    except Exception as exc:
        logger.debug("Apply model: models not listed: %s", exc)
        return []
    agent = getattr(services.settings, "agent", None)
    general = bool(_setting(services, "apply_model_general", False))   # a general small instruct model may serve too
    main_size = next((m.size_bytes for m in models if m.name == main_model and m.size_bytes), None)
    found = []
    for info in models:
        name = str(getattr(info, "name", "") or "")
        if not name or name == main_model or getattr(info, "source", "ollama") != "ollama":
            continue
        if any(hint in name.lower() for hint in EMBEDDING_HINTS) or "embedding" in (getattr(info, "capabilities", None) or []):
            continue
        profile = profile_of(info, agent)
        if profile.size_class != SMALL or not (profile.coder or general):
            continue
        if main_size and info.size_bytes and info.size_bytes > main_size * MAX_SHARE_OF_MAIN:
            continue                                      # an apply model is much smaller than the model it helps
        found.append((profile.coder, info))
    # Coder-tuned models first, then the most capable
    return [info for _, info in sorted(found, key=lambda item: (not item[0], -(item[1].size_bytes or 0), item[1].name))]


async def choose_apply_model(services: ModelAccess, main_model: str) -> ApplyModel | None:
    """The apply model to use now (None: off, none installed, or every candidate would evict the loaded model)."""
    wanted = mode_of(services)
    if wanted.lower() == MODE_OFF or not wanted:
        return None
    if wanted.lower() == MODE_AUTO:
        candidates = await _candidates(services, main_model)
    else:
        try:
            info = await services.models.get(wanted)
        except Exception:
            info = None
        if info is None:
            logger.info("Apply model %s is not installed: not used (ollama pull %s to use it)", wanted, wanted)
            return None
        candidates = [info]
    if not candidates:
        return None
    residency = getattr(services, "residency", None)
    if residency is None:
        return ApplyModel(candidates[0].name, {}, False)
    resident = []
    for info in candidates:
        if await residency.is_resident(info.name):
            resident.append(info)
    for info in resident + [c for c in candidates if c not in resident]:
        if await residency.fits_alongside(info.name):     # already loaded, or loading it evicts nothing
            loaded = info in resident
            options = await residency.resident_options(info.name) if loaded else {}
            return ApplyModel(info.name, options, loaded)
    logger.info("Apply model not used: every candidate would evict the loaded model")
    return None


# --------------------------------------------------------------------------- #
# Merge
# --------------------------------------------------------------------------- #

def _context_tokens(prompt: str, original: str) -> int:
    tokens = int((len(prompt) + len(original) * 1.15) / CHARS_PER_TOKEN) + CONTEXT_MARGIN_TOKENS
    return max(MIN_CONTEXT, -(-tokens // 1024) * 1024)


async def merge_edit(context: Any, path: Path, original: str, request: ApplyRequest) -> tuple[str, str] | None:
    """
    (merged file, apply model) when the apply model produced a valid merge; None otherwise (no model, too long,
    timeout, invalid result). Never raises.
    """
    services: ModelAccess = context.services
    try:
        max_lines = int(_setting(services, "apply_model_max_lines", DEFAULT_MAX_LINES) or DEFAULT_MAX_LINES)
        if original.count("\n") + 1 > max_lines:
            return None
        model = await choose_apply_model(services, getattr(context, "model_name", "") or "")
        if model is None:
            return None
        name = Path(path).name
        prompt = APPLY_PROMPT.format(name=name, original=original.rstrip("\n"), edit=request.edit)
        needed = _context_tokens(prompt, original)
        options = dict(model.options)
        if "num_ctx" in options and int(options["num_ctx"]) < needed:
            logger.info("Apply model %s is loaded with a context too small for %s", model.name, name)
            return None
        options.setdefault("num_ctx", needed)
        options.update(temperature=0.0, num_predict=int(len(original) * 1.3 / CHARS_PER_TOKEN) + 512, seed=17)
        try:
            from engine.core.i18n import msg
            await context.status(msg("Merging the edit with the apply model {model}", model=model.name))
        except Exception as exc:
            logger.debug("Apply-model status update failed: %s", exc)
        timeout = float(_setting(services, "apply_model_timeout_s", DEFAULT_TIMEOUT_S) or DEFAULT_TIMEOUT_S)
        try:
            reply = await asyncio.wait_for(
                services.ollama.chat(model.name, [{"role": "user", "content": prompt}], think=False, options=options),
                timeout=timeout)
        finally:
            # A model was (being) loaded, also by a request that timed out or failed: ask Ollama again next time
            if not model.loaded and getattr(services, "residency", None) is not None:
                services.residency.invalidate()
        text = reply.get("content", "") if isinstance(reply, dict) else str(reply or "")
        merged = extract_file(text, original)
        problem = validate_merge(original, merged, request, path)
        if problem:
            logger.info("Fast apply of %s (%s) by %s rejected: %s", name, request.kind, model.name, problem)
            return None
        logger.info("Fast apply of %s (%s) by %s accepted", name, request.kind, model.name)
        return merged, model.name
    except asyncio.CancelledError:
        raise
    except Exception as exc:                               # a help: the normal error message stays
        logger.info("Fast apply not done for %s: %s", getattr(path, "name", path), exc)
        return None


def merged_note(model: str, kind: str) -> str:
    """First line of the tool result after a fast apply (for the model: not translated)."""
    what = {"patch": "the patch did not match the file", "sketch": "the content had placeholders for omitted code"}.get(
        kind, "the text to replace was not found exactly")
    return (f"Note: {what}; the local apply model {model} merged the intended edit into the file and the result was "
            "validated. Check the diff below.\n")


def edit_request(pairs: list[tuple[str, str]]) -> ApplyRequest:
    """Request for search/replace edits that did not match (edit_file, multi_edit)."""
    parts = []
    for number, (old, new) in enumerate(pairs, 1):
        label = f"Edit {number}: replace" if len(pairs) > 1 else "Replace"
        parts.append(f"{label} this fragment (it may not match the file exactly; find the corresponding lines):\n"
                     f"```\n{old}\n```\nwith:\n```\n{new}\n```")
    old_lines = {_squeezed(line) for old, _ in pairs for line in old.splitlines()}
    changed = [line for _, new in pairs for line in new.splitlines() if _squeezed(line) not in old_lines]
    return ApplyRequest("\n\n".join(parts), "\n".join(new for _, new in pairs), "\n".join(old for old, _ in pairs),
                        "edit", "\n".join(changed))   # unchanged context lines may be misremembered: not required


def patch_request(patch: str, old_lines: list[str], new_lines: list[str], added_lines: list[str]) -> ApplyRequest:
    """old_lines: context + removed lines of the hunks; new_lines: context + added; added_lines: the '+' lines."""
    return ApplyRequest("Apply this unified diff (its context lines may not match the file exactly):\n"
                        f"```diff\n{patch.strip()}\n```", "\n".join(new_lines), "\n".join(old_lines), "patch",
                        "\n".join(added_lines))


def sketch_request(sketch: str, symbol: str = "") -> ApplyRequest:
    if symbol:
        edit = (f"Replace the definition of `{symbol}` with this one; its placeholder comments stand for the unchanged "
                f"original lines of that definition:\n```\n{sketch}\n```")
    else:
        edit = ("The new version of the file, where placeholder comments stand for unchanged original code:\n"
                f"```\n{sketch}\n```")
    return ApplyRequest(edit, sketch, None, "sketch")
