"""
A recipe file: parsing, validation, parameters and templates (goose-compatible subset).

    version: 1.0.0
    title: Weekly report
    description: summarises the changes of the week
    instructions: You write concise reports for {{ audience }}.        # the role of the run (optional with a prompt)
    prompt: Summarise the git log of the last {{ days }} days into report.md
    parameters:
      - key: days
        input_type: number           # string | number | boolean | date | file | select
        requirement: optional        # required | optional | user_prompt (asked like required)
        default: 7
        description: how many days
      - key: audience
        input_type: select
        options: [developers, managers]
        requirement: required
    extensions:                      # what the run may use; mapped to CarlEgid tools ONLY when allowed
      - type: builtin
        name: developer              # -> code + files tools
      - type: stdio
        name: github                 # -> the tools of the configured MCP server "github" (never started by a recipe)
    settings:
      goose_model: qwen3:8b          # used only when installed and the chat model is "Auto"
      temperature: 0.3
      max_turns: 20                  # can only lower the step budget
    retry:
      max_retries: 2                 # further turns while a check fails
      timeout_seconds: 120           # per check command
      checks:
        - type: shell
          command: test -s report.md
      on_failure: rm -f report.md    # cleanup before a retry (screened like the checks)
    sub_recipes:                     # steps run BEFORE the prompt, in order, each in its own chat (runner.py)
      - name: scan_api
        path: security-scan.yaml     # a recipe file of data/recipes (owner only), or
        values: {area: "{{ audience }}"}   # its parameters ({{ key }} = the parent's values)
      - name: scan_ui
        recipe:                      # an inline recipe (CarlEgid extension; network users: inline only)
          title: UI scan
          prompt: List the UI issues of {{ area }}
          parameters: [{key: area}]
        values: {area: frontend}

What changes in CarlEgid (by design, reported by validate()):
  - extensions never add capabilities: the run keeps only the tools they map to among the ones the user already has;
    an unknown builtin or an MCP server that is not configured and connected is reported and ignored;
  - goose_provider is ignored (everything runs on the local models); `response` (JSON schema), `activities` and
    template constructs other than {{ key }} are reported as not supported;
  - sub_recipes run one after the other (never in parallel: one GPU), not as tools the model may call: their final
    answers are handed to the prompt's turn (fan-out, check each finding, reduce). A sub-recipe's own sub_recipes
    are not run (one level);
  - file parameters are passed as paths (their content is not inserted).
Unknown top-level keys are reported, never fatal. CarlEgid's own verification of coding turns still applies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import yaml

from engine.agents.custom.definition import SOURCE_RECIPE, AgentDefinition, clean_options, slug
from engine.core.i18n import mark, msg

MAX_RECIPE_BYTES = 128 * 1024
MAX_PARAMETERS = 30
MAX_CHECKS = 10
MAX_RETRIES = 5
DEFAULT_CHECK_TIMEOUT_S = 120
MAX_CHECK_TIMEOUT_S = 600
MAX_TEXT_CHARS = 20_000
INPUT_TYPES = ("string", "number", "boolean", "date", "file", "select")
REQUIREMENTS = ("required", "optional", "user_prompt")
KNOWN_KEYS = {"version", "title", "description", "instructions", "prompt", "parameters", "extensions", "settings",
              "retry", "activities", "author", "response", "sub_recipes"}
NOT_SUPPORTED_KEYS = {"response": mark("response: the JSON response schema is not enforced"),
                      "activities": mark("activities: the suggested prompts are not shown")}
SUB_RECIPES_OFF_NOTE = mark("sub_recipes: sub-recipes are not run")
MAX_SUB_RECIPES = 10
SUB_RECIPE_KEYS = {"name", "path", "recipe", "values", "description", "sequential_when_repeated"}
SUB_RECIPE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
KNOWN_SETTINGS = {"goose_provider", "goose_model", "temperature", "max_turns"}
TEMPLATE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
OTHER_TEMPLATE = re.compile(r"\{%|\{\{[^}]*\|[^}]*\}\}")
# goose built-in extensions -> CarlEgid tool groups / tools
BUILTIN_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "developer": ("code", "files"),
    "computercontroller": ("computer", "web", "documents", "files"),
    "memory": ("memory",),
    "chatrecall": ("memory",),
    "todo": ("update_todos",),
    "autovisualiser": ("presentation",),
}
MCP_TYPES = {"stdio", "sse", "streamable_http", "streamablehttp", "http"}
# Always kept when the extensions restrict the tools: the agent's own bookkeeping
BASE_TOOLS = ("update_working_memory", "update_todos", "ask_user")


class RecipeError(ValueError):
    """The recipe cannot be used (not YAML, no title, no instructions nor prompt, invalid parameter values)."""


@dataclass
class RecipeParameter:
    key: str
    input_type: str = "string"
    requirement: str = "required"
    description: str = ""
    default: Any = None
    options: list[str] = field(default_factory=list)

    @property
    def required(self) -> bool:
        return self.requirement in ("required", "user_prompt") and self.default in (None, "")

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "input_type": self.input_type, "requirement": self.requirement,
                "description": self.description, "default": self.default, "options": list(self.options),
                "required": self.required}


@dataclass
class SubRecipe:
    """One entry of sub_recipes: an inline recipe or the name of a recipe file of data/recipes (loaded by the runner)."""
    name: str
    path: str = ""
    recipe: "Recipe | None" = None
    values: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "path": self.path, "inline": self.recipe is not None, "values": dict(self.values),
                "title": self.recipe.title if self.recipe is not None else "",
                "report": list(self.recipe.report) if self.recipe is not None else []}


@dataclass
class Recipe:
    title: str
    description: str = ""
    instructions: str = ""
    prompt: str = ""
    parameters: list[RecipeParameter] = field(default_factory=list)
    extensions: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    checks: list[str] = field(default_factory=list)
    on_failure: str = ""
    max_retries: int = 0
    check_timeout_s: float = DEFAULT_CHECK_TIMEOUT_S
    report: list[str] = field(default_factory=list)      # what was not used, and why (shown before running)
    sub_recipes: list[SubRecipe] = field(default_factory=list)

    @property
    def name(self) -> str:
        return slug(self.title) or "recipe"

    @property
    def runs_commands(self) -> bool:
        """True when the recipe or one of its inline sub-recipes has shell checks (owner only)."""
        return bool(self.checks) or any(sub.recipe is not None and sub.recipe.checks for sub in self.sub_recipes)

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "name": self.name, "description": self.description,
                "instructions": self.instructions, "prompt": self.prompt,
                "parameters": [p.to_dict() for p in self.parameters], "extensions": list(self.extensions),
                "settings": dict(self.settings), "checks": list(self.checks), "on_failure": self.on_failure,
                "max_retries": self.max_retries, "check_timeout_s": self.check_timeout_s, "report": list(self.report),
                **({"sub_recipes": [sub.to_dict() for sub in self.sub_recipes]} if self.sub_recipes else {})}

    def normalized_yaml(self) -> str:
        """The supported subset as YAML (an imported goose recipe, cleaned of what CarlEgid does not use)."""
        data: dict[str, Any] = {"version": "1.0.0", "title": self.title}
        for key in ("description", "instructions", "prompt"):
            if getattr(self, key):
                data[key] = getattr(self, key)
        if self.parameters:
            data["parameters"] = [{k: v for k, v in (("key", p.key), ("input_type", p.input_type),
                                                     ("requirement", p.requirement), ("description", p.description),
                                                     ("default", p.default), ("options", p.options)) if v not in (None, "", [])}
                                  for p in self.parameters]
        if self.extensions:
            data["extensions"] = [{k: v for k, v in ext.items() if k in ("type", "name")} for ext in self.extensions]
        if self.settings:
            data["settings"] = dict(self.settings)
        if self.checks or self.max_retries:
            retry: dict[str, Any] = {"max_retries": self.max_retries, "timeout_seconds": int(self.check_timeout_s),
                                     "checks": [{"type": "shell", "command": c} for c in self.checks]}
            if self.on_failure:
                retry["on_failure"] = self.on_failure
            data["retry"] = retry
        if self.sub_recipes:
            data["sub_recipes"] = [{"name": sub.name, **({"path": sub.path} if sub.path else {}),
                                    **({"recipe": yaml.safe_load(sub.recipe.normalized_yaml())} if sub.recipe else {}),
                                    **({"values": dict(sub.values)} if sub.values else {})} for sub in self.sub_recipes]
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _text(value, limit: int = MAX_TEXT_CHARS) -> str:
    return str(value or "").strip()[:limit] if not isinstance(value, (dict, list)) else ""


def _parameter(raw: Any, report: list[str]) -> RecipeParameter | None:
    if isinstance(raw, dict) and isinstance(raw.get("key"), bool):        # YAML 1.1: on / yes / no unquoted
        report.append(msg("Parameter skipped: its key was read as true/false by YAML (quote it, e.g. 'on')"))
        return None
    if not isinstance(raw, dict) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", str(raw.get("key") or "")):
        report.append(msg("Parameter skipped (no valid key): {value}", value=str(raw)[:80]))
        return None
    input_type = str(raw.get("input_type") or "string").strip().lower()
    if input_type not in INPUT_TYPES:
        report.append(msg("Parameter {key}: unknown type {type}, read as string", key=raw["key"], type=input_type))
        input_type = "string"
    requirement = str(raw.get("requirement") or "required").strip().lower()
    if requirement not in REQUIREMENTS:
        report.append(msg("Parameter {key}: unknown requirement {value}, read as required", key=raw["key"], value=requirement))
        requirement = "required"
    options = [str(o) for o in raw.get("options") or []] if isinstance(raw.get("options"), list) else []
    if input_type == "select" and not options:
        report.append(msg("Parameter {key}: a select without options, read as string", key=raw["key"]))
        input_type = "string"
    default = raw.get("default")
    if isinstance(default, bool):
        default = "true" if default else "false"
    elif default is not None:
        default = str(default)
    return RecipeParameter(str(raw["key"]), input_type, requirement, _text(raw.get("description"), 300), default, options)


def _retry(raw: Any, recipe: Recipe) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict):
        recipe.report.append(msg("retry is not a mapping: ignored"))
        return
    try:
        wanted = int(raw.get("max_retries") or 0)
    except (TypeError, ValueError):
        recipe.report.append(msg("retry.max_retries is not a number: 0 retries"))
        wanted = 0
    if wanted > MAX_RETRIES:
        recipe.report.append(msg("retry.max_retries lowered to {count}", count=MAX_RETRIES))
    recipe.max_retries = max(0, min(MAX_RETRIES, wanted))
    try:
        timeout = float(raw.get("timeout_seconds") or DEFAULT_CHECK_TIMEOUT_S)
        recipe.check_timeout_s = max(1.0, min(MAX_CHECK_TIMEOUT_S, timeout))
    except (TypeError, ValueError):
        recipe.report.append(msg("retry.timeout_seconds is not a number: {seconds} s", seconds=DEFAULT_CHECK_TIMEOUT_S))
    for check in (raw.get("checks") or [])[:MAX_CHECKS] if isinstance(raw.get("checks"), list) else []:
        if isinstance(check, dict) and str(check.get("type") or "shell") == "shell" and str(check.get("command") or "").strip():
            recipe.checks.append(str(check["command"]).strip()[:2000])
        else:
            recipe.report.append(msg("Check skipped (only shell checks with a command): {value}", value=str(check)[:80]))
    on_failure = raw.get("on_failure")
    if on_failure:
        recipe.on_failure = str(on_failure).strip()[:2000]
    for key in raw:
        if key not in {"max_retries", "timeout_seconds", "checks", "on_failure", "on_failure_timeout_seconds"}:
            recipe.report.append(msg("Unknown key retry.{key}: ignored", key=key))


def _sub_recipes(raw: Any, recipe: Recipe, depth: int) -> None:
    """The sub_recipes entries (inline ones parsed now, files loaded by the runner); problems are reported."""
    if raw in (None, [], ""):
        return
    if depth > 0:
        recipe.report.append(msg("sub_recipes of a sub-recipe are not run (one level only)"))
        return
    if not isinstance(raw, list):
        recipe.report.append(msg("sub_recipes is not a list: ignored"))
        return
    if len(raw) > MAX_SUB_RECIPES:
        recipe.report.append(msg("Only the first {count} sub-recipes are run", count=MAX_SUB_RECIPES))
    for entry in raw[:MAX_SUB_RECIPES]:
        name = str(entry.get("name") or "").strip() if isinstance(entry, dict) else ""
        if not SUB_RECIPE_NAME.fullmatch(name) or any(sub.name == name for sub in recipe.sub_recipes):
            recipe.report.append(msg("Sub-recipe skipped (no valid or unique name): {value}", value=str(entry)[:80]))
            continue
        for key in entry:
            if key not in SUB_RECIPE_KEYS:
                recipe.report.append(msg("Unknown key sub_recipes.{key}: ignored", key=key))
        raw_values = entry.get("values") if isinstance(entry.get("values"), dict) else {}
        values = {str(k): ("true" if v is True else "false" if v is False else str(v))
                  for k, v in raw_values.items() if v is not None and not isinstance(v, (dict, list))}
        sub = SubRecipe(name, values=values)
        if isinstance(entry.get("recipe"), dict):
            try:
                sub.recipe = _from_mapping(entry["recipe"], depth + 1)
            except RecipeError as exc:
                recipe.report.append(msg("Sub-recipe {name} skipped: {error}", name=name, error=exc.args[0]))
                continue
        elif str(entry.get("path") or "").strip():
            sub.path = str(entry["path"]).strip()[:200]
        else:
            recipe.report.append(msg("Sub-recipe {name} skipped: it needs a path or an inline recipe", name=name))
            continue
        recipe.sub_recipes.append(sub)


def parse_recipe(text: str) -> Recipe:
    """The recipe of a YAML (or JSON) text; RecipeError when it cannot be used. Never runs anything."""
    if len((text or "").encode("utf-8", errors="replace")) > MAX_RECIPE_BYTES:
        raise RecipeError(msg("Recipe file too large (at most {size} KB)", size=MAX_RECIPE_BYTES // 1024))
    try:
        data = yaml.safe_load(text or "")
    except yaml.YAMLError as exc:
        raise RecipeError(msg("The recipe is not valid YAML: {error}", error=str(exc).splitlines()[0])) from exc
    if isinstance(data, dict) and isinstance(data.get("recipe"), dict):
        data = data["recipe"]                     # a goose deeplink/export wraps the recipe in "recipe:"
    if not isinstance(data, dict):
        raise RecipeError(msg("The recipe must be a YAML mapping"))
    return _from_mapping(data, 0)


def _from_mapping(data: dict, depth: int) -> Recipe:
    """The recipe of a parsed mapping (depth 1: an inline sub-recipe, whose own sub_recipes are not run)."""
    title = _text(data.get("title"), 120)
    if not title:
        raise RecipeError(msg("The recipe has no title"))
    recipe = Recipe(title=title, description=_text(data.get("description"), 1000),
                    instructions=_text(data.get("instructions")), prompt=_text(data.get("prompt")))
    if not recipe.instructions and not recipe.prompt:
        raise RecipeError(msg("The recipe needs instructions or a prompt"))
    for key in data:
        if key not in KNOWN_KEYS:
            recipe.report.append(msg("Unknown key {key}: ignored", key=key))
        elif key in NOT_SUPPORTED_KEYS and data.get(key):
            recipe.report.append(msg(NOT_SUPPORTED_KEYS[key]))
    raw_parameters = data.get("parameters") or []
    for raw in raw_parameters[:MAX_PARAMETERS] if isinstance(raw_parameters, list) else []:
        parameter = _parameter(raw, recipe.report)
        if parameter and all(p.key != parameter.key for p in recipe.parameters):
            recipe.parameters.append(parameter)
    raw_extensions = data.get("extensions") or []
    for raw in raw_extensions if isinstance(raw_extensions, list) else []:
        if isinstance(raw, dict) and str(raw.get("name") or "").strip():
            recipe.extensions.append({"type": str(raw.get("type") or "builtin").strip().lower(),
                                      "name": str(raw["name"]).strip()[:80]})
        else:
            recipe.report.append(msg("Extension skipped (no name): {value}", value=str(raw)[:80]))
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    for key, value in settings.items():
        if key not in KNOWN_SETTINGS:
            recipe.report.append(msg("Unknown setting {key}: ignored", key=key))
        elif key == "goose_provider":
            recipe.report.append(msg("settings.goose_provider ignored: CarlEgid runs on the local models"))
        else:
            recipe.settings[key] = value
    _retry(data.get("retry"), recipe)
    _sub_recipes(data.get("sub_recipes"), recipe, depth)
    declared = {p.key for p in recipe.parameters}
    used = set(TEMPLATE.findall(recipe.instructions)) | set(TEMPLATE.findall(recipe.prompt))
    for key in sorted(used - declared):
        recipe.report.append(msg("Parameter {key} is used in the text but not declared: left as it is", key=key))
    for key in sorted(declared - used):
        recipe.report.append(msg("Parameter {key} is declared but never used", key=key))
    if OTHER_TEMPLATE.search(recipe.instructions + recipe.prompt):
        recipe.report.append(msg("Template blocks and filters are not supported (only simple placeholders): left as they are"))
    return recipe


# --------------------------------------------------------------------------- #
# Parameters and templates
# --------------------------------------------------------------------------- #

TRUE_WORDS, FALSE_WORDS = {"true", "yes", "y", "1", "on"}, {"false", "no", "n", "0", "off"}


def coerce(parameter: RecipeParameter, value: Any) -> str:
    """The value as text for the template; RecipeError when it does not fit the type."""
    text = str(value).strip() if value is not None else ""
    if parameter.input_type == "number":
        try:
            number = float(text)
        except ValueError as exc:
            raise RecipeError(msg("Parameter {key}: a number is needed", key=parameter.key)) from exc
        return str(int(number)) if number.is_integer() else str(number)
    if parameter.input_type == "boolean":
        lowered = text.lower()
        if lowered not in TRUE_WORDS | FALSE_WORDS:
            raise RecipeError(msg("Parameter {key}: true or false is needed", key=parameter.key))
        return "true" if lowered in TRUE_WORDS else "false"
    if parameter.input_type == "date":
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError as exc:
            raise RecipeError(msg("Parameter {key}: a date YYYY-MM-DD is needed", key=parameter.key)) from exc
    if parameter.input_type == "select" and text not in parameter.options:
        raise RecipeError(msg("Parameter {key}: choose one of {options}", key=parameter.key,
                              options=", ".join(parameter.options)))
    return text[:4000]


def resolve_values(recipe: Recipe, values: dict[str, Any] | None) -> dict[str, str]:
    """Typed values for every parameter (defaults filled); RecipeError listing the missing required ones."""
    values = {str(k): v for k, v in (values or {}).items()}
    unknown = sorted(set(values) - {p.key for p in recipe.parameters})
    if unknown:
        raise RecipeError(msg("Unknown parameters: {names}", names=", ".join(unknown)))
    resolved: dict[str, str] = {}
    missing = []
    for parameter in recipe.parameters:
        given = values.get(parameter.key)
        if given is None or str(given).strip() == "":
            if parameter.default not in (None, ""):
                given = parameter.default
            elif parameter.required:
                missing.append(parameter.key)
                continue
            else:
                resolved[parameter.key] = ""
                continue
        resolved[parameter.key] = coerce(parameter, given)
    if missing:
        raise RecipeError(msg("Missing parameters: {names}", names=", ".join(missing)))
    return resolved


def fill(template: str, values: dict[str, str]) -> str:
    """{{ key }} replaced by the values; undeclared keys are left as they are."""
    return TEMPLATE.sub(lambda m: values.get(m.group(1), m.group(0)), template or "")


@dataclass
class RenderedRecipe:
    recipe: Recipe
    values: dict[str, str]
    instructions: str
    prompt: str

    @property
    def message(self) -> str:
        """The first user message of the run: the prompt, else the instructions."""
        return self.prompt or self.instructions


def render(recipe: Recipe, values: dict[str, Any] | None) -> RenderedRecipe:
    resolved = resolve_values(recipe, values)
    return RenderedRecipe(recipe, resolved, fill(recipe.instructions, resolved), fill(recipe.prompt, resolved))


# --------------------------------------------------------------------------- #
# Extensions -> tools, and the agent definition of the run
# --------------------------------------------------------------------------- #

def map_extensions(recipe: Recipe, tools: list) -> tuple[tuple[str, ...] | None, list[dict[str, str]]]:
    """
    (tool allowlist of the run, status of every extension). No extensions: None (no restriction, as a normal turn).
    `tools`: every tool the engine has now (MCP tools only when their server is configured and connected).
    """
    if not recipe.extensions:
        return None, []
    allowed: list[str] = list(BASE_TOOLS)
    statuses: list[dict[str, str]] = []
    for extension in recipe.extensions:
        name, kind = extension["name"], extension["type"]
        key = name.strip().lower().replace("_", "").replace("-", "").replace(" ", "")
        if kind in ("builtin", "platform") and key in BUILTIN_EXTENSIONS:
            allowed += BUILTIN_EXTENSIONS[key]
            statuses.append({"name": name, "status": "mapped", "detail": ", ".join(BUILTIN_EXTENSIONS[key])})
        elif kind in MCP_TYPES or kind not in ("builtin", "platform"):
            server_tools = [t.name for t in tools if getattr(t, "group", "") == "mcp"
                            and str(getattr(getattr(t, "_connection", None), "name", "")).lower() == name.lower()]
            if server_tools:
                allowed += server_tools
                statuses.append({"name": name, "status": "mapped", "detail": msg("MCP server {name}", name=name)})
            else:
                statuses.append({"name": name, "status": "unavailable",
                                 "detail": msg("no configured and connected MCP server named {name} (a recipe never "
                                               "starts one: add it in Settings > MCP)", name=name)})
        else:
            statuses.append({"name": name, "status": "unavailable", "detail": msg("unknown built-in extension")})
    return tuple(dict.fromkeys(allowed)), statuses


def agent_definition(rendered: RenderedRecipe, tools: list) -> AgentDefinition:
    """The recipe as the agent of its turns (engine/agents/custom/turn.py applies it, restrict-only)."""
    recipe = rendered.recipe
    allowlist, statuses = map_extensions(recipe, tools)
    options = clean_options({"temperature": recipe.settings.get("temperature")}) if "temperature" in recipe.settings else {}
    try:
        max_steps = max(1, int(recipe.settings["max_turns"])) if recipe.settings.get("max_turns") else None
    except (TypeError, ValueError):
        max_steps = None
    ignored = tuple(f"extension {s['name']}: {s['detail']}" for s in statuses if s["status"] != "mapped")
    return AgentDefinition(
        name=recipe.name, label=recipe.title, description=recipe.description,
        # With a prompt the instructions are the role of the run; without one they ARE the request (the message)
        instructions=rendered.instructions if rendered.prompt else "",
        model=str(recipe.settings.get("goose_model") or "").strip(), tools=allowlist, source=SOURCE_RECIPE,
        options=options, max_steps=max_steps, ignored=ignored,
    )


def validation(recipe: Recipe, tools: list) -> dict[str, Any]:
    """What the interface / CLI shows before a run: the recipe, its parameters, extensions and the report."""
    _, statuses = map_extensions(recipe, tools)
    return {**recipe.to_dict(), "extensions": statuses or [], "normalized": recipe.normalized_yaml()}
