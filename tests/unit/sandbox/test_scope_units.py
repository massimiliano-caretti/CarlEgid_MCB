"""Transient systemd scopes of the sandbox: unique names, stopped after each run (engine/sandbox/core/limits.py, exits.py)."""

import os

from engine.sandbox import core as sb


def test_scope_unit_names_are_unique_and_released():
    """Time-derived scope names repeated within minutes ("Unit ... already exists"); a run's scope is stopped after it."""
    names = {sb.new_unit_name() for _ in range(2000)}
    assert len(names) == 2000 and all(name.startswith(f"carlegid-{os.getpid()}-") for name in names)
    limits = sb.ResourceLimits(cpu_s=10, memory_mb=512, open_files=64, processes=64, file_size_mb=10)
    if sb.systemd_scope_works():
        import subprocess
        unit = sb.new_unit_name()
        wrapper, _ = sb.limits_prefix(limits, unit)
        for _ in range(2):                                       # the same plan twice, like two LaTeX passes
            assert subprocess.run([*wrapper, "true"], capture_output=True).returncode == 0
            from engine.sandbox.core.exits import release_unit
            release_unit(unit)
        shown = subprocess.run(["systemctl", "--user", "show", f"{unit}.scope", "-p", "LoadState", "--value"],
                               capture_output=True, text=True).stdout.strip()
        assert shown in ("not-found", "")


SCRIPT = """d='a b'; for f in one two; do printf '%s/%s;' "${d}" "${f}"; done
cat > out.js <<'EOF'
const show = (n) => `$${n} ${unset} $$ %h %%`;
EOF"""


def test_the_limits_wrapper_runs_a_command_exactly_as_given(tmp_path):
    """systemd-run replaces ${NAME} and $$ in a command before its shell reads it (2026-12-26: a JavaScript template
    literal written from the shell lost its variable, a loop its file names)."""
    import subprocess

    wrapper, _ = sb.limits_prefix(sb.ResourceLimits(cpu_s=10, memory_mb=512, open_files=64, processes=64, file_size_mb=10))
    run = subprocess.run([*wrapper, "/bin/bash", "-c", SCRIPT], cwd=tmp_path, capture_output=True, text=True)
    assert (run.stdout, run.stderr) == ("a b/one;a b/two;", "")
    assert (tmp_path / "out.js").read_text() == "const show = (n) => `$${n} ${unset} $$ %h %%`;\n"
    words = ["${HOME}", "$HOME", "$$"]
    literal = subprocess.run([*wrapper, "/usr/bin/printf", "%s|", *words], capture_output=True, text=True)
    assert literal.stdout == "".join(f"{word}|" for word in words)


def test_the_probe_falls_back_to_a_systemd_that_does_not_know_the_option(monkeypatch):
    from types import SimpleNamespace

    from engine.sandbox.core import detection, limits
    calls = []

    def run(command, **_):
        calls.append(command)
        return SimpleNamespace(returncode=1 if detection.LITERAL_COMMAND in command else 0)

    monkeypatch.setattr(detection, "_probe_cache", {})
    monkeypatch.setattr(detection.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(detection.sys, "platform", "linux")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1")
    monkeypatch.setattr(detection.subprocess, "run", run)
    assert detection.systemd_scope_works() and len(calls) == 2 and detection.systemd_scope_options() == []
    assert detection.LITERAL_COMMAND not in limits.limits_prefix(limits.ResourceLimits(memory_mb=64))[0]
