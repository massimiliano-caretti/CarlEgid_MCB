"""
The fixed prompts of the speculation-per-turn-kind A/B (scripts/bench/speculation_kind_ab.py), three per kind:

    edit    a generated Python module and a change to make: the whole file back (most of it copied)
    quote   an original passage and a rewrite that keeps it: typos corrected, key sentences quoted, a formal register
    chat    free questions: new text, little of the prompt repeated
    tool    an agent step with three tools offered (TOOLS): the answer is one tool call's JSON, the structured output
            where a model's own MTP draft was measured to pay (Unsloth Studio, 2026-11-30: about 77% accepted)

Deterministic (no randomness, no file read): the same prompts on every machine and every run.
"""

from __future__ import annotations

from dataclasses import dataclass

EDIT, QUOTE, CHAT, TOOL = "edit", "quote", "chat", "tool"
KINDS = (EDIT, QUOTE, CHAT, TOOL)
MAX_TOKENS = {EDIT: 1400, QUOTE: 600, CHAT: 400, TOOL: 160}  # the whole file / passage; a chat answer; one call
FILL = {EDIT: 0.8, QUOTE: 0.5, CHAT: 1.0, TOOL: 0.4}  # share of max_tokens an answer is expected to write (estimate)


@dataclass(frozen=True)
class Prompt:
    kind: str
    name: str
    text: str

    @property
    def max_tokens(self) -> int:
        return MAX_TOKENS[self.kind]

    def tokens(self) -> int:
        """A rough token count of the prompt (4 characters a token): the duration estimate only."""
        return max(1, len(self.text) // 4)


# --------------------------------------------------------------------------- #
# edit: a module of small functions, changed in one place or in a few
# --------------------------------------------------------------------------- #

FIELDS = ("price", "weight", "length", "width", "height", "volume", "speed", "distance", "duration", "count",
          "ratio", "score")


def module_source() -> str:
    """About 110 lines of plain Python: one dataclass and a function per field."""
    lines = ['"""Measurements of a parcel and the checks the warehouse runs on them."""', "",
             "from __future__ import annotations", "", "from dataclasses import dataclass", "", "",
             "@dataclass", "class Parcel:"]
    lines += [f"    {name}: float = 0.0" for name in FIELDS]
    for name in FIELDS:
        lines += ["", "", f"def check_{name}(parcel: Parcel, limit: float) -> bool:",
                  f'    """True when the {name} of the parcel is positive and within the limit."""',
                  f"    value = parcel.{name}",
                  "    if value <= 0:",
                  "        return False",
                  "    return value <= limit"]
    lines += ["", "", "def check_all(parcel: Parcel, limits: dict[str, float]) -> list[str]:",
              '    """The names of the checks the parcel fails."""',
              "    failed = []"]
    lines += [f'    if not check_{name}(parcel, limits.get("{name}", 0.0)):\n        failed.append("{name}")'
              for name in FIELDS]
    lines += ["    return failed", ""]
    return "\n".join(lines)


EDIT_TASKS = (
    ("rename", "Rename the function check_weight to check_mass everywhere (its definition and its call). "
               "Return the WHOLE file with the change, nothing else."),
    ("strict", "Make every check_* function reject a value equal to the limit (use < instead of <=). "
               "Return the WHOLE file with the changes, nothing else."),
    ("docstring", "Add the sentence 'Values come from the scale at the dock.' to the docstring of the module and "
                  "a type alias Limits = dict[str, float] used by check_all. Return the WHOLE file, nothing else."),
)


# --------------------------------------------------------------------------- #
# quote: an original passage, rewritten while keeping most of it
# --------------------------------------------------------------------------- #

PASSAGE = (
    "The old mill stood at the bend of the river for almost three centuries. Its wheel turned in every season, "
    "slower in the dry summers and faster when the snow melted in the hills. The miller's family kept a book in "
    "which each harvest was written down: the weight of the grain, the price paid, the names of the farmers who "
    "brought it. In the year of the great flood the water rose above the second window, and the book was carried "
    "to the attic by the youngest daughter, who later became the first woman in the valley to run a mill on her "
    "own. She replaced the wooden gears with iron ones, opened a small school for the children of the workers and "
    "wrote, in the same book, that a mill is only as good as the trust of the people who bring it their bread. "
    "When the railway reached the town, most mills closed within ten years, but hers survived by grinding chestnut "
    "flour for the bakers of the city. Today the building is a museum, and the book lies open in a glass case at "
    "the entrance, at the page of the flood.")
TYPOS = (("almost", "allmost"), ("season", "seasom"), ("harvest", "harvset"), ("daughter", "daugther"),
         ("replaced", "repalced"), ("survived", "survivied"), ("entrance", "entrence"))


def passage_with_typos() -> str:
    text = PASSAGE
    for right, wrong in TYPOS:
        text = text.replace(right, wrong, 1)
    return text


QUOTE_TASKS = (
    ("typos", "Correct the spelling mistakes of this text and return the WHOLE corrected text, nothing else:\n\n"),
    ("quotes", "Summarise this text in three points, each quoting word for word the sentence it comes from:\n\n"),
    ("formal", "Rewrite this text in a formal register, keeping every sentence and every fact in the same order:\n\n"),
)

# --------------------------------------------------------------------------- #
# chat: new text
# --------------------------------------------------------------------------- #

CHAT_TASKS = (
    ("sky", "Explain to a ten-year-old why the sky is blue during the day and red at sunset."),
    ("weekend", "Suggest a relaxed plan for a rainy weekend at home with two friends who like cooking."),
    ("poem", "Write a short poem about the first cold morning of autumn."),
)


# --------------------------------------------------------------------------- #
# tool: one tool call, its arguments taken from the request (TOOLS go with the request, ask() in the live module)
# --------------------------------------------------------------------------- #

def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


TOOLS = (
    _tool("read_file", "Read a text file of the project.", {
        "path": {"type": "string", "description": "path relative to the project root"},
        "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    _tool("run_command", "Run a shell command in the project folder and return its output.", {
        "command": {"type": "string"}, "timeout_s": {"type": "integer"},
        "working_directory": {"type": "string"}}, ["command"]),
    _tool("search_code", "Search the project's files for a regular expression.", {
        "pattern": {"type": "string"}, "glob": {"type": "string", "description": "file filter, e.g. **/*.py"},
        "case_sensitive": {"type": "boolean"}}, ["pattern"]),
)

TOOL_TASKS = (
    ("read", "Open lines 40 to 120 of engine/llm/backends/llamacpp/server_args.py so we can look at the parser."),
    ("run", "Run the unit tests in tests/unit/llm with pytest, quietly, stopping at the first failure, with a "
            "timeout of 600 seconds."),
    ("search", "Find every Python file under engine/ that calls check_weight, case sensitive."),
)


def prompts() -> list[Prompt]:
    """The twelve prompts in their fixed order (kinds interleaved, so heat drift falls on every kind alike)."""
    source = module_source()
    edit = [Prompt(EDIT, name, f"{task}\n\n```python\n{source}\n```") for name, task in EDIT_TASKS]
    quote = [Prompt(QUOTE, name, task + (passage_with_typos() if name == "typos" else PASSAGE))
             for name, task in QUOTE_TASKS]
    chat = [Prompt(CHAT, name, task) for name, task in CHAT_TASKS]
    tool = [Prompt(TOOL, name, task) for name, task in TOOL_TASKS]
    return [kind[i] for i in range(3) for kind in (edit, quote, chat, tool)]
