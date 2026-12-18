"""
Permission rules by tool and command pattern (allow / deny / ask), the format of Claude Code's settings.json:

    allow: ["Bash(npm test:*)", "Read(src/**)"]
    deny:  ["Bash(git push:*)", "WebFetch"]
    ask:   ["Bash(git commit:*)"]

An entry is "Tool" (every call of the tool) or "Tool(specifier)". Tool names are Claude Code's (ALIASES: Bash ->
run_shell + shell_session, Read -> the file readers, Edit / Write -> the file editors, WebFetch -> fetch_webpage,
WebSearch -> web_search...), CarlEgid's own names (run_shell, git_status...), and MCP tools as they are named
(mcp__<server>__<tool>; "mcp__<server>" or "mcp__<server>__*" = every tool of that server).

Specifiers, by the kind of the tool a rule reaches:
  shell tools      a command: exact ("npm test") or a prefix ("git push:*", also "git push *"). Matched on the
                   PARSED command (engine/security/shell: quotes, wrappers like timeout / env / bash -c, $(...)),
                   never on a substring: `echo "git push"` is not `git push`. A compound line (&&, ;, |, $(...)) is
                   allowed only when EVERY command in it is allowed (and none is sudo, remote or known only at run
                   time, D67); denied / asked when ANY command in it matches.
  path tools       a glob on the paths of the call: "src/**", "*.env", "./docs/*.md" relative to the chat's project
                   (its working folder without one), "~/x" from home, "//abs/x" absolute. Allow = every path
                   matches; deny / ask = any path matches.
  fetch_webpage    "domain:example.com" (that host and its subdomains).
  anything else    a specifier CarlEgid cannot judge: a deny or ask rule then covers the whole tool (fails closed),
                   an allow rule is ignored.

Precedence: deny > ask > allow > the existing policy (permission_manager.py). decide() only says which rule decides;
what an allow can never bypass is enforced by the callers (engine/agents/loop/rule_check.py).
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from engine.tools.framework.base import Tool, ToolContext

logger = logging.getLogger(__name__)

ALLOW, ASK, DENY = "allow", "ask", "deny"
LEARNED_SOURCE = "learned rule"                    # the source of a learned rule's guard (engine/memory/rule_hooks)
EFFECTS = (DENY, ASK, ALLOW)                       # in order of precedence

# Claude Code's tool names -> CarlEgid's tools
ALIASES: dict[str, tuple[str, ...]] = {
    "Bash": ("run_shell", "shell_session"),
    "Read": ("read_file", "list_directory", "search_code", "find_files", "file_outline", "inspect_file"),
    "Grep": ("search_code",),
    "Glob": ("find_files",),
    "LS": ("list_directory",),
    "Edit": ("edit_file", "multi_edit", "replace_symbol", "apply_patch", "write_file", "edit_notebook", "refactor"),
    "MultiEdit": ("multi_edit",),
    "Write": ("write_file",),
    "NotebookEdit": ("edit_notebook",),
    "WebFetch": ("fetch_webpage",),
    "WebSearch": ("web_search",),
}
SHELL_TOOLS = frozenset({"run_shell", "shell_session"})
SHELL_COMMAND_ACTIONS = frozenset({"run", "start"})        # shell_session actions that carry a command
FETCH_TOOLS = frozenset({"fetch_webpage"})
RULE_SYNTAX = re.compile(r"^\s*([A-Za-z0-9_.*-]+)\s*(?:\((.*)\))?\s*$", re.DOTALL)
MAX_RULES = 500                                     # per source and effect


# --------------------------------------------------------------------------- #
# The rule model
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Rule:
    """One entry as written, with where it came from."""
    text: str                  # "Bash(npm test:*)"
    effect: str                # allow | ask | deny
    tool: str                  # "Bash", "run_shell", "mcp__github__create_issue"
    specifier: str | None      # "npm test:*"; None = the whole tool
    source: str                # settings | project settings | chat settings | CarlEgid.md | .claude/settings.json
    base: str = ""             # folder that relative path specifiers start from ("" = the chat's project)

    @property
    def whole_tool(self) -> bool:
        return self.specifier is None

    def reaches(self, tool_name: str) -> bool:
        """Does this rule name this CarlEgid tool (alias, own name, MCP server or glob)?"""
        if self.tool in ALIASES:
            return tool_name in ALIASES[self.tool]
        if self.tool == tool_name:
            return True
        if self.tool.startswith("mcp__") and tool_name.startswith("mcp__"):
            server = self.tool.removesuffix("__*")
            if self.tool.count("__") == 1 or self.tool.endswith("__*"):
                return tool_name.startswith(server + "__")
        return "*" in self.tool and fnmatch.fnmatchcase(tool_name, self.tool)

    def public(self) -> dict[str, Any]:
        return {"rule": self.text, "effect": self.effect, "tool": self.tool, "specifier": self.specifier,
                "source": self.source}


@dataclass
class RuleSet:
    """Every rule of a chat, by effect; problems = entries not understood (shown in the effective-rules route)."""
    rules: list[Rule] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.rules)

    def of(self, effect: str) -> list[Rule]:
        return [rule for rule in self.rules if rule.effect == effect]

    def whole_tool_denials(self, tool_names: Iterable[str]) -> dict[str, Rule]:
        """name -> the deny rule that removes the whole tool (it is taken out of the turn's tool list)."""
        denials = [rule for rule in self.rules if rule.effect == DENY and rule.whole_tool]
        found: dict[str, Rule] = {}
        for name in tool_names:
            rule = next((r for r in denials if r.reaches(name)), None)
            if rule is not None:
                found[name] = rule
        return found


@dataclass(frozen=True)
class RuleDecision:
    effect: str
    rule: Rule

    @property
    def label(self) -> str:
        return f"{self.rule.text} ({self.rule.source})"


def parse_entries(raw: Any, source: str, base: str = "", problems: list[str] | None = None) -> list[Rule]:
    """Rules of one {allow: [...], deny: [...], ask: [...]} block; an entry not understood goes to `problems`."""
    if not isinstance(raw, dict):
        if raw not in (None, "", {}) and problems is not None:
            problems.append(f"{source}: not a mapping of allow / deny / ask lists")
        return []
    rules: list[Rule] = []
    for effect in EFFECTS:
        entries = raw.get(effect) or []
        if isinstance(entries, str):
            entries = [entries]
        if not isinstance(entries, list):
            if problems is not None:
                problems.append(f"{source}: {effect} is not a list")
            continue
        for entry in entries[:MAX_RULES]:
            rule = parse_rule(entry, effect, source, base)
            if rule is None:
                if problems is not None:
                    problems.append(f"{source}: {str(entry)[:120]!r} not understood")
                continue
            rules.append(rule)
    return rules


def parse_rule(entry: Any, effect: str, source: str, base: str = "") -> Rule | None:
    """"Tool" or "Tool(specifier)"; None when it is not a rule."""
    if not isinstance(entry, str) or not entry.strip() or effect not in EFFECTS:
        return None
    match = RULE_SYNTAX.match(entry)
    if not match:
        return None
    tool, specifier = match.group(1), match.group(2)
    specifier = specifier.strip() if specifier is not None else None
    if specifier in ("", "*"):
        specifier = None                                     # "Bash()" / "Bash(*)" = the whole tool
    return Rule(entry.strip(), effect, tool, specifier, source, base)


class PermissionRuleError(ValueError):
    """A stored block with an entry that is not a rule."""


def validate_entries(raw: Any) -> dict[str, list[str]]:
    """The block as it may be stored ({allow, deny, ask} of rule texts); PermissionRuleError naming what is wrong."""
    problems: list[str] = []
    rules = parse_entries(raw, "rules", problems=problems)
    if problems:
        raise PermissionRuleError("; ".join(problems))
    return {effect: [rule.text for rule in rules if rule.effect == effect] for effect in EFFECTS}


# --------------------------------------------------------------------------- #
# Matching one rule against one call
# --------------------------------------------------------------------------- #

def _command_of(tool_name: str, arguments: dict) -> str | None:
    if tool_name == "shell_session" and str(arguments.get("action") or "run") not in SHELL_COMMAND_ACTIONS:
        return None
    command = arguments.get("command")
    return command if isinstance(command, str) and command.strip() else None


def _pattern_words(specifier: str) -> tuple[list[str], bool] | None:
    """(words, is_prefix) of a command specifier; None when it does not parse."""
    text, prefix = specifier.strip(), False
    if text.endswith(":*"):
        text, prefix = text[:-2], True
    elif text.endswith(" *"):
        text, prefix = text[:-2], True
    try:
        words = shlex.split(text)
    except ValueError:
        return None
    return (words, prefix) if words else None


def _words_match(pattern: tuple[list[str], bool], argv: list[str], strict_program: bool) -> bool:
    """argv starts with (or is) the pattern; the program by its name, by its exact path when strict (allow rules)."""
    words, prefix = pattern
    if len(argv) < len(words) or (not prefix and len(argv) != len(words)):
        return False
    program = argv[0] if strict_program or "/" in words[0] else os.path.basename(argv[0])
    return program == words[0] and argv[1:len(words)] == words[1:]


@dataclass
class _ParsedCommand:
    """The commands of one line: as written (raw) and with their wrappers removed (invocations)."""
    raw: list[list[str]]
    invocations: list[Any]
    ok: bool = True


def parse_command(command: str) -> _ParsedCommand:
    """One parse per call, with the shell lexer and unwrapper of the security guards."""
    from engine.security.shell.shell_parse import parse_shell
    from engine.security.shell.shell_unwrap import ASSIGNMENT, unwrap

    try:
        simple = parse_shell(command)
        raw = []
        for item in simple:
            argv = list(item.argv)
            while argv and ASSIGNMENT.match(argv[0]):
                argv.pop(0)
            if argv:
                raw.append(argv)
        invocations = [invocation for item in simple for invocation in unwrap(item)]
        return _ParsedCommand(raw, invocations)
    except Exception as exc:                                   # unparsable: no allow, deny / ask fail closed
        logger.debug("Command not parsed for the permission rules: %s", exc)
        return _ParsedCommand([], [], ok=False)


def _unknown_program(invocation: Any) -> bool:
    from engine.security.shell.shell_parse import TOO_DEEP
    from engine.security.shell.shell_unwrap import DYNAMIC

    return bool(invocation.argv) and invocation.argv[0] in (DYNAMIC, TOO_DEEP)


def command_matches_any(rule: Rule, parsed: _ParsedCommand) -> bool:
    """Deny / ask: ANY command of the line matches (as written or unwrapped; sudo counts as a word)."""
    pattern = _pattern_words(rule.specifier or "")
    if pattern is None or not parsed.ok:
        return True                                            # fails closed
    candidates = list(parsed.raw)
    for invocation in parsed.invocations:
        if invocation.argv and not _unknown_program(invocation):
            candidates.append(list(invocation.argv))
            if invocation.sudo:
                candidates.append(["sudo", *invocation.argv])
    return any(_words_match(pattern, argv, strict_program=False) for argv in candidates)


def command_allowed(rules: list[Rule], parsed: _ParsedCommand) -> Rule | None:
    """Allow: EVERY real command of the line is covered by one of `rules`; the first rule used, or None."""
    if not parsed.ok:
        return None
    patterns = [(rule, _pattern_words(rule.specifier or "")) for rule in rules]
    patterns = [(rule, pattern) for rule, pattern in patterns if pattern is not None]
    first: Rule | None = None
    for invocation in parsed.invocations:
        if not invocation.argv:
            continue                                           # only redirections: judged by the impact checks
        if _unknown_program(invocation) or invocation.sudo or invocation.remote:
            return None                                        # never pre-approved by a rule (D67, sudo, ssh)
        rule = next((r for r, pattern in patterns if _words_match(pattern, list(invocation.argv), strict_program=True)), None)
        if rule is None:
            return None
        first = first or rule
    return first


def glob_regex(pattern: str) -> re.Pattern:
    """A gitignore-like glob on a path: ** any folders, * and ? inside one name."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + "(?:/.*)?$")             # a folder covers what is inside it


def path_pattern(specifier: str, base: Path) -> re.Pattern:
    """The absolute pattern of a path specifier ("//abs", "~/home", anything else from `base`)."""
    text = specifier.strip()
    if text.startswith("//"):
        root, rest = Path("/"), text[2:]
    elif text.startswith("~/"):
        root, rest = Path.home(), text[2:]
    else:
        root, rest = base, text.removeprefix("./").lstrip("/")
    rest = rest.rstrip("/")
    while rest.endswith("/**"):
        rest = rest[:-3]                                       # "src/**" = the folder and everything in it
    try:
        root = Path(os.path.realpath(root))
    except OSError:
        pass
    prefix = re.escape(str(root).rstrip("/"))
    if rest in ("", "**"):
        return re.compile(prefix + "(?:/.*)?$")                # everything under the root
    if "/" not in rest:
        rest = "**/" + rest                                    # a bare name ("*.env"): in any folder
    return re.compile(prefix + "/" + glob_regex(rest).pattern)


def _host_matches(specifier: str, url: str) -> bool | None:
    if not specifier.startswith("domain:"):
        return None
    domain = specifier[len("domain:"):].strip().lower().lstrip(".")
    host = (urlsplit(url if "//" in url else "//" + url).hostname or "").lower()
    return bool(domain) and (host == domain or host.endswith("." + domain))


# --------------------------------------------------------------------------- #
# The decision for one call
# --------------------------------------------------------------------------- #

def _specifier_kind(tool: "Tool") -> str:
    if tool.name in SHELL_TOOLS:
        return "command"
    if tool.name in FETCH_TOOLS:
        return "domain"
    return "path" if getattr(tool, "path_scope", None) else ""


def _targets(tool: "Tool", arguments: dict, context: "ToolContext") -> list[Path]:
    from engine.tools.framework.call_paths import call_target_paths

    try:
        return [Path(os.path.realpath(p)) for p in call_target_paths(tool, arguments, context)]
    except Exception as exc:                                    # malformed arguments: no path to judge
        logger.debug("Paths of %s not read for the permission rules: %s", tool.name, exc)
        return []


def decide(ruleset: RuleSet, tool: "Tool", arguments: dict, context: "ToolContext") -> RuleDecision | None:
    """The rule that decides this call (deny > ask > allow), or None (the existing policy decides)."""
    reaching = [rule for rule in ruleset.rules if rule.reaches(tool.name)]
    if not reaching:
        return None
    kind = _specifier_kind(tool)
    arguments = arguments if isinstance(arguments, dict) else {}
    parsed: _ParsedCommand | None = None
    targets: list[Path] | None = None
    base_default = Path(context.project_root or context.workspace)

    def matches(rule: Rule, every: bool) -> bool:
        nonlocal parsed, targets
        if rule.whole_tool:
            return True
        if kind == "command":
            command = _command_of(tool.name, arguments)
            if command is None:
                return False
            parsed = parsed or parse_command(command)
            return command_matches_any(rule, parsed)          # (allow is judged on the whole line below)
        if kind == "domain":
            url = arguments.get("url")
            hit = _host_matches(rule.specifier or "", url) if isinstance(url, str) else False
            return (not every) if hit is None else bool(hit)  # unknown specifier: deny / ask fail closed
        if kind == "path":
            targets = targets if targets is not None else _targets(tool, arguments, context)
            if not targets:
                return False
            regex = path_pattern(rule.specifier or "", Path(rule.base) if rule.base else base_default)
            found = [bool(regex.match(str(target))) for target in targets]
            return all(found) if every else any(found)
        return not every                                       # a specifier this tool has no meaning for

    for effect in (DENY, ASK):
        rule = next((r for r in reaching if r.effect == effect and matches(r, every=False)), None)
        if rule is not None:
            return RuleDecision(effect, rule)
    allows = [r for r in reaching if r.effect == ALLOW]
    whole = next((r for r in allows if r.whole_tool), None)
    if whole is not None:
        return RuleDecision(ALLOW, whole)
    if kind == "command":
        command = _command_of(tool.name, arguments)
        if command is None:
            return None
        rule = command_allowed(allows, parsed or parse_command(command))
        return RuleDecision(ALLOW, rule) if rule is not None else None
    rule = next((r for r in allows if kind in ("path", "domain") and matches(r, every=True)), None)
    return RuleDecision(ALLOW, rule) if rule is not None else None
