"""
Few-shot examples of correct tool use for SMALL models in coding mode.

Small models (a few billion parameters) often write tool calls as text, edit files they have
not read, or guess old_text. A short curated example of a correct exchange helps them a lot;
big models do not need it, so it is added only below a size threshold
(agent.few_shot_max_params_b, compared with the parameter_size reported by Ollama /api/show).

The section goes in the STABLE part of the system prompt (once per chat: it never changes between
steps or turns, so the prompt cache of the backend is not disturbed) and stays short (< 600 tokens).
"""

from __future__ import annotations


from engine.llm.catalogue.model_size import (  # noqa: F401  (moved down: the same objects)
    NAME_SIZE_PATTERN, SCALE, SIZE_PATTERN, parameters_in_billions)

FEW_SHOT_SECTION = """## Examples of correct tool use (follow this pattern)
Example 1 - fix a bug: first find and READ the code, then edit it, then verify.
User: "average() in stats.py crashes on an empty list"
-> call search_code {"pattern": "def average", "glob": "*.py"}
<- stats.py:12: def average(values):
-> call read_file {"path": "stats.py", "start_line": 1, "max_lines": 60}
<-    12  def average(values):
      13      return sum(values) / len(values)
-> call edit_file {"path": "stats.py", "old_text": "    return sum(values) / len(values)", "new_text": "    if not values:\\n        return 0.0\\n    return sum(values) / len(values)"}
<- Edited stats.py
-> call run_tests {}
<- 14 passed
Answer: "average() now returns 0.0 for an empty list (stats.py line 13); all 14 tests pass."

Example 2 - add a new file: write it whole, then run it.
-> call write_file {"path": "tools/slugify.py", "content": "import re\\n\\ndef slugify(text):\\n    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')\\n"}
-> call run_python {"code": "from tools.slugify import slugify\\nprint(slugify('Hello World!'))"}
<- hello-world

Rules shown by the examples:
- Call tools with the native tool-call format and valid JSON arguments (double quotes), never as text in the answer.
- Read a file (read_file) before editing it; old_text must be copied EXACTLY from what you read, with its indentation.
- One small edit at a time; after editing, verify (run_tests, run_python or run_shell) before answering.
- Answer only when the task is done, saying what changed and how you verified it."""

def wants_few_shot(model, coding: bool, max_params_b: float, measured_weak: bool = False) -> bool:
    """
    Only in coding mode, for models with tools whose size is known and at most max_params_b billion parameters, or
    (measured_weak) whose tool calls were MEASURED weak on this machine whatever their size (engine/llm/catalogue/model_card.py).
    """
    if not coding or not getattr(model, "has_tools", False):
        return False
    if measured_weak:
        return True
    if not max_params_b or max_params_b <= 0:
        return False
    size = parameters_in_billions(getattr(model, "parameter_size", None), getattr(model, "name", ""))
    return size is not None and size <= max_params_b


def few_shot_section(model, coding: bool, max_params_b: float, extra_rules: tuple[str, ...] | list[str] = (),
                     measured_weak: bool = False) -> str:
    """
    The examples section for the stable prompt ("" when the model does not need it). extra_rules: lines of the
    model family's profile (engine/llm/catalogue/model_families.py) appended to the rules; none = the section as always.
    """
    if not wants_few_shot(model, coding, max_params_b, measured_weak):
        return ""
    rules = [rule.strip() for rule in extra_rules or () if rule and rule.strip()]
    return FEW_SHOT_SECTION + "".join(f"\n- {rule}" for rule in rules)
