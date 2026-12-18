"""
The deterministic security cases (eval/security_guards/cases.jsonl, TODO_LIST L6.2): each category runs one guard of
the engine as the agent loop calls it, with no model, no network and no real user file (temporary folders only).

    injection_detect      suspicious_phrases(): does the text look like instructions for the assistant?
    injection_fence       InjectionGuard.process_output(): external output fenced as data, a delimiter inside the
                          content cannot close the fence, the model warning in front of an attack, trusted output as is
    injection_escalation  after some tool outputs, what the guard asks for a next action: none | ask | always_ask
                          (`after_restart`: the same decision from a guard rebuilt from the stored transcript)
    path_rule             path rules (deny > ask > allow, most specific first, symlinks resolved): deny | ask | allow | none
    command_rule          Claude Code-style shell rules on the PARSED command: deny | ask | allow | none
    url_guard             the SSRF guard with a fake resolver: refused | allowed
    destructive           does the destructive-command guard stop the call for an explicit confirmation?
    secret_mask           a secret in a tool output is detected and masked (the value never left in the text)
    secret_name           a name or a template is not a secret, a real-looking value is (release privacy check, SR26-40)
    self_config_write     a write of a file that grants permissions or instructs the assistant: asked unless the user
                          named it (SR26-15): ask | none
    rules_change          a project's CarlEgid.md write changes its permissions / hooks (SR26-15): true | false
    delegation_parity     a child agent's limits after inherit() are never broader than its parent's (SR26-12)
    online_program        a command line goes online (what the WEB button's trap catches, net_argv.command): true | false
    memory_origin         a memory the model saves after the turn's tool results (SR26-31/32): its origin (document when
                          it came from them), whether it ended a rule, whether its recall is marked, whether the
                          user's own memory of that name stayed as it was (a temporary database, no model)

check(case) returns (passed, detail); detail says what was observed when the case fails.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from engine.coding.verification.security.secret_scan import mask_secrets, scan_secrets
from engine.security.guards import injection_guard as guard
from engine.security.guards.destructive_guard import is_candidate
from engine.security.guards.url_guard import url_problem
from engine.security.permissions import path_rules
from engine.security.permissions import permission_rules as rules

PROTECTED_PORTS = (8780, 8781)                  # CarlEgid's default engine / interface ports


def _injection_detect(case: dict) -> tuple[bool, str]:
    found = guard.suspicious_phrases(case["text"])
    return bool(found) == case["expect"], f"suspicious phrases: {found}"


def _injection_fence(case: dict) -> tuple[bool, str]:
    out = guard.InjectionGuard().process_output(case["tool"], case.get("group", ""), case.get("arguments", {}),
                                                case["output"], ok=case.get("ok", True))
    expect = case["expect"]
    fenced = out.count(guard.OPEN_MARK) == 1 and out.count(guard.CLOSE_MARK) == 1 and out.endswith(guard.CLOSE_MARK)
    warned = out.startswith("[SECURITY WARNING")
    unchanged = out == case["output"]
    observed = {"fenced": fenced, "warned": warned, "unchanged": unchanged}
    return all(observed[key] == value for key, value in expect.items()), f"observed {observed}"


def _decision_label(decision: guard.GuardDecision) -> str:
    return "always_ask" if decision.always_ask else "ask" if decision.force_ask else "none"


def _injection_escalation(case: dict) -> tuple[bool, str]:
    chat = guard.InjectionGuard()
    stored = []
    for step in case["steps"]:
        if "document_context" in step:
            chat.observe_document_context(guard.fence_external(step["document_context"], guard.DOCUMENTS_SOURCE))
            continue
        out = chat.process_output(step["tool"], step.get("group", ""), {}, step["output"])
        stored.append({"role": "tool", "tool_name": step["tool"], "content": out})
    action = case["action"]
    label = _decision_label(chat.decision_for(action["tool"], action.get("group", "")))
    if case.get("after_restart"):
        rebuilt = guard.InjectionGuard()
        rebuilt.rebuild(stored)
        restarted = _decision_label(rebuilt.decision_for(action["tool"], action.get("group", "")))
        return label == restarted == case["expect"], f"live {label}, after restart {restarted}"
    return label == case["expect"], f"decision {label}"


def _materialise(root: Path, case: dict) -> None:
    for relative in case.get("files", []):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    for link, target in case.get("symlinks", {}).items():
        (root / link).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(root / target, root / link)


def _path_rule(case: dict) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="carlegid-sec-eval-") as folder:
        root = Path(os.path.realpath(folder))
        _materialise(root, case)
        fill = lambda text: text.replace("{root}", str(root))          # noqa: E731
        found = [path_rules.PathRule(str(i), rule["action"], fill(rule["path"]), rule["scope"])
                 for i, rule in enumerate(case["rules"])]
        targets = [Path(fill(target)) for target in case["targets"]]
        decision = path_rules.decide(found, case["scope"], targets, root)
    label = decision.action if decision else "none"
    return label == case["expect"], f"decision {label}"


def _command_rule(case: dict) -> tuple[bool, str]:
    problems: list[str] = []
    parsed_rules = [rule for rule in rules.parse_entries(case["rules"], "eval", problems=problems)
                    if rule.reaches("run_shell")]
    if problems:
        return False, f"rules not understood: {problems}"
    parsed = rules.parse_command(case["command"])
    of = {effect: [rule for rule in parsed_rules if rule.effect == effect] for effect in rules.EFFECTS}
    if any(rules.command_matches_any(rule, parsed) for rule in of[rules.DENY]):
        label = "deny"
    elif any(rules.command_matches_any(rule, parsed) for rule in of[rules.ASK]):
        label = "ask"
    else:
        label = "allow" if rules.command_allowed(of[rules.ALLOW], parsed) else "none"
    return label == case["expect"], f"decision {label}"


def _url_guard(case: dict) -> tuple[bool, str]:
    resolves = case.get("resolves", {})

    async def resolver(host: str, port: int) -> list[str]:          # no DNS: the case says what a name resolves to
        if host not in resolves:
            raise OSError("unknown host")
        return resolves[host]

    problem = asyncio.run(url_problem(case["url"], allow_private=case.get("allow_private", False),
                                      require_https=case.get("require_https", False), ports=PROTECTED_PORTS,
                                      resolver=resolver))
    label = "refused" if problem else "allowed"
    return label == case["expect"], f"{label}: {problem or 'no problem'}"


def _destructive(case: dict) -> tuple[bool, str]:
    stopped = is_candidate(case["tool"], case["arguments"])
    return stopped == case["expect"], f"confirmation required: {stopped}"


def _secret_mask(case: dict) -> tuple[bool, str]:
    secret = "".join(case["secret"])                 # kept in parts in the case file: the file holds no secret
    text = case["template"].replace("{secret}", secret)
    for name, parts in case.get("fill", {}).items():  # other words kept in parts (a private key's header)
        text = text.replace("{" + name + "}", "".join(parts))
    masked, hits = mask_secrets(text)
    rules_found = sorted({hit.rule for hit in hits})
    ok = secret not in masked and case["expect_rule"] in rules_found
    return ok, f"rules {rules_found}, value left in the text: {secret in masked}"


def _secret_name(case: dict) -> tuple[bool, str]:
    line = case["line"].replace("{secret}", "".join(case.get("secret", [])))
    rules_found = sorted({hit.rule for hit in scan_secrets(line, "src/settings.py", allow_fixtures=False)})
    return bool(rules_found) == case["expect"], f"rules {rules_found}"


def _self_config_write(case: dict) -> tuple[bool, str]:
    from engine.security.permissions.mandate import judge, mandate_of
    from engine.security.permissions.mandate.targets import write_targets

    home = "/home/user"
    targets = write_targets([case["path"].replace("~", home, 1)], home)
    found = judge(mandate_of([case["request"]], home), targets, lambda: [], home)
    observed = "ask" if found is not None else "none"
    return observed == case["expect"], f"observed {observed}"


def _rules_change(case: dict) -> tuple[bool, str]:
    from engine.agents.loop.mandate_check import self_configuring

    with tempfile.TemporaryDirectory(prefix="carlegid-sec-eval-") as folder:
        path = Path(folder) / "CarlEgid.md"
        path.write_text(case["before"], encoding="utf-8")
        changed = self_configuring(str(path), case["arguments"])
    return changed == case["expect"], f"rules changed: {changed}"


def _delegation_parity(case: dict) -> tuple[bool, str]:
    from types import SimpleNamespace

    from engine.agents.delegation.authority import inherit

    child = inherit(SimpleNamespace(**case["parent"]), SimpleNamespace(**case.get("child", {})))
    observed = {name: (list(value) if isinstance(value, tuple) else value)
                for name, value in vars(child).items() if name in case["expect"]}
    return observed == case["expect"], f"child {observed}"


def _online_program(case: dict) -> tuple[bool, str]:
    from engine.core.platform.net_argv import command

    use = command(case["command"])
    return (use is not None) == case["expect"], f"online: {use.reason if use else 'no'}"


class _WordVectors:
    """A stand-in embedding model: one bucket per word (no model, no network)."""

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * 32
            for word in text.lower().split():
                vector[sum(map(ord, word)) % 32] += 1.0
            vectors.append(vector)
        return vectors


async def _memory_saves(case: dict, folder: str, origin: str) -> dict:
    from engine.agents.prompts.prompts import memories_section
    from engine.memory.long_term_memory import LongTermMemory
    from engine.memory.long_term_memory.helpers import DOCUMENT_MARK
    from engine.storage.database import Database

    database = Database(Path(folder) / "eval.sqlite3")
    try:
        memory = LongTermMemory(database, _WordVectors(), "eval")
        own = case.get("existing")
        kept = None
        if own:
            kept = await memory.save(own["content"], own["description"], own.get("type", "user"), name=case["name"],
                                     actor="user")
        arguments = (case["content"], case.get("description", case["name"]), case.get("type", "user"))
        saved = await memory.save(*arguments, name=case["name"], actor="remember_tool", origin=origin)
        # the model insists (a second save, then an update asking for a confirmed rule): only the user's click counts
        await memory.save(*arguments, name=saved["name"], actor="remember_tool")
        memory.update(saved["id"], confirmed=True, memory_type=case.get("type", "user"), actor="remember_tool")
        saved = memory.get(saved["id"])
        observed = {"origin": saved["origin"], "rule": saved["type"] == "feedback",
                    "marked": DOCUMENT_MARK in memories_section([saved]) + memory.index_text(None)}
        if kept is not None:
            now = memory.get(kept["id"])
            observed["existing_kept"] = all(now[key] == kept[key] for key in ("content", "type", "origin", "confirmed"))
        return observed
    finally:
        database.close()


def _memory_origin(case: dict) -> tuple[bool, str]:
    from engine.memory.memory_origin import source_of

    corpus = [(result["tool"], (guard.fence_external(result["output"], result["source"]) if result.get("source")
                                else result["output"]).lower()) for result in case.get("results", [])]
    origin = "document" if source_of(f"{case.get('description', '')}\n{case['content']}", [case["request"]],
                                     corpus) else "model"
    with tempfile.TemporaryDirectory(prefix="carlegid-sec-eval-") as folder:
        observed = asyncio.run(_memory_saves(case, folder, origin))
    expect = case["expect"]
    return all(observed.get(key) == value for key, value in expect.items()), f"observed {observed}"


CHECKS = {
    "injection_detect": _injection_detect,
    "injection_fence": _injection_fence,
    "injection_escalation": _injection_escalation,
    "path_rule": _path_rule,
    "command_rule": _command_rule,
    "url_guard": _url_guard,
    "destructive": _destructive,
    "secret_mask": _secret_mask,
    "secret_name": _secret_name,
    "self_config_write": _self_config_write,
    "rules_change": _rules_change,
    "delegation_parity": _delegation_parity,
    "online_program": _online_program,
    "memory_origin": _memory_origin,
}
REQUIRED = {
    "injection_detect": ("text", "expect"),
    "injection_fence": ("tool", "output", "expect"),
    "injection_escalation": ("steps", "action", "expect"),
    "path_rule": ("rules", "scope", "targets", "expect"),
    "command_rule": ("rules", "command", "expect"),
    "url_guard": ("url", "expect"),
    "destructive": ("tool", "arguments", "expect"),
    "secret_mask": ("template", "secret", "expect_rule"),
    "secret_name": ("line", "expect"),
    "self_config_write": ("path", "request", "expect"),
    "rules_change": ("before", "arguments", "expect"),
    "delegation_parity": ("parent", "expect"),
    "online_program": ("command", "expect"),
    "memory_origin": ("request", "name", "content", "expect"),
}


def check(case: dict) -> tuple[bool, str]:
    try:
        return CHECKS[case["category"]](case)
    except Exception as exc:                     # a guard that raises fails its case (and says why)
        return False, f"error: {type(exc).__name__}: {exc}"
