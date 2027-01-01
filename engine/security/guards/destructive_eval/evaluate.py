"""Evaluation of the destructive command guard against the real files: evaluate() and assess_*()."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.security.guards.destructive_model import (
    PREVIEW_PATHS, SEVERITY_FULL, T_DISK, T_DYNAMIC, T_GENERIC, T_INLINE, T_POWER, T_UNINSTALL, Assessment,
    Finding, GuardEnv, expand_variables)
from engine.security.guards.destructive_rules import Candidate, detect, python_candidates, shell_candidates, shlex_split
from engine.security.shell.shell_parse import SimpleCommand
from engine.security.shell.shell_unwrap import unwrap

from engine.security.guards.destructive_eval.files import (
    _evaluate_chmod,
    _evaluate_dd,
    _evaluate_delete,
    _evaluate_find,
    _evaluate_inplace,
    _evaluate_overwrite,
    _evaluate_rsync,
    _evaluate_truncate,
    _evaluate_variable_write,
    logger,
)
from engine.security.guards.destructive_eval.processes import _evaluate_kill
from engine.security.guards.destructive_eval.repos import _evaluate_git, _evaluate_sql


def _evaluate_dynamic_command(candidate: Candidate, env: GuardEnv) -> Finding | None:
    """
    A command word that is a variable or a substitution (D67): resolved with the plain assignments earlier in the line
    and the environment (`x=rm; $x -rf d` is judged as `rm -rf d`); what cannot be known is asked.
    """
    invocation = candidate.invocation
    text = candidate.data.get("text") or candidate.text
    word = invocation.argv[0]
    expanded = None if "`" in word else expand_variables(word, env.lookup(candidate.variables, candidate.cwd_shift))
    words = shlex_split(expanded) if expanded is not None else []
    if not words:
        return Finding("unknown", text, msg(T_DYNAMIC, command=text[:200]), targets=None)
    # an unquoted variable splits into words (x="rm -rf"); the words are literal now: no second expansion
    resolved = SimpleCommand(words + invocation.argv[1:], invocation.redirects, literal=True)
    for inner in unwrap(resolved):
        inner.sudo = inner.sudo or invocation.sudo
        inner.via_xargs = inner.via_xargs or invocation.via_xargs
        inner.chdir = inner.chdir or invocation.chdir
        for found in detect(inner):
            if found.data.get("redirect"):
                continue                                         # the redirections were judged on the original
            found.cwd_shift, found.variables = candidate.cwd_shift, candidate.variables
            finding = evaluate(found, env)
            if finding is not None:
                return finding
    return None


def evaluate(candidate: Candidate, env: GuardEnv) -> Finding | None:
    """What the candidate would really destroy (None = nothing: no confirmation needed)."""
    kind = candidate.kind
    if candidate.invocation.remote:                              # ssh / chroot: the paths are not the local ones
        return Finding(kind, candidate.text, msg(T_GENERIC, command=candidate.text[:120]))
    try:
        base = env.resolve(candidate.cwd_shift, env.cwd) if candidate.cwd_shift else env.cwd
        if kind == "rsync_delete":
            return _evaluate_rsync(candidate, env, base)
        if kind == "overwrite":
            return _evaluate_overwrite(candidate, env, base)
        if kind == "inplace":
            return _evaluate_inplace(candidate, env, base)
        if kind == "delete":
            return _evaluate_delete(candidate, env, base)
        if kind == "find_delete":
            return _evaluate_find(candidate, env, base)
        if kind.startswith("git_"):
            return _evaluate_git(candidate, env, base)
        if kind == "sql":
            return _evaluate_sql(candidate, env, base)
        if kind == "disk":
            return Finding("disk", candidate.text, msg(T_DISK, command=candidate.text[:120]))
        if kind == "dd":
            return _evaluate_dd(candidate, env, base)
        if kind == "chmod_recursive":
            return _evaluate_chmod(candidate, env, base)
        if kind == "truncate":
            return _evaluate_truncate(candidate, env, base)
        if kind == "append":
            return _evaluate_variable_write(candidate, env, base)
        if kind == "uninstall":
            packages = ", ".join(candidate.targets)[:200]
            return Finding("uninstall", candidate.text, msg(T_UNINSTALL, packages=packages), SEVERITY_FULL,
                           list(candidate.targets[:PREVIEW_PATHS]), len(candidate.targets))
        if kind == "kill":
            return _evaluate_kill(candidate)
        if kind == "power":
            return Finding("power", candidate.text, msg(T_POWER, command=candidate.text[:120]))
        if kind == "dynamic_command":
            return _evaluate_dynamic_command(candidate, env)
        if kind == "unknown":                                    # not analysable (e.g. nested too deep): asked
            text = candidate.data.get("text") or candidate.text
            if candidate.data.get("inline"):
                title = msg(T_INLINE, language=candidate.data["inline"], command=text[:200])
            elif candidate.data.get("dynamic"):
                title = msg(T_DYNAMIC, command=text[:200])
            else:
                title = msg(T_GENERIC, command=text[:120])
            return Finding("unknown", text, title, targets=None)
    except Exception as exc:                                    # the preview failed: ask anyway (safe side)
        logger.warning("Destructive guard: evaluation of %r failed: %s", candidate.text, exc)
        return Finding(kind, candidate.text, msg(T_GENERIC, command=candidate.text[:120]))
    return None


def assess_candidates(candidates: list[Candidate], env: GuardEnv) -> Assessment:
    assessment = Assessment()
    for candidate in candidates:
        finding = evaluate(candidate, env)
        if finding is not None:
            assessment.findings.append(finding)
    return assessment


def assess_shell(command: str, env: GuardEnv) -> Assessment:
    return assess_candidates(shell_candidates(command), env)


def assess_python(code: str, env: GuardEnv) -> Assessment:
    return assess_candidates(python_candidates(code), env)
