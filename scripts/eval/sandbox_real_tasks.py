"""
SBX-REAL (TODO 1.0 item 8): the sandbox on real tasks, and an escape battery. No model, CPU only, no network.

    python scripts/eval/sandbox_real_tasks.py [--tasks 01,02] [--no-probes] [--no-references] [--out FILE]
    python scripts/eval/sandbox_real_tasks.py --dry-run          lists the tasks and probes, runs nothing

1. References: every bench/suite_v2 task's reference solution (solution/, never shown to an agent) applied to a copy of
   its repository, its hidden checks run twice: on the host and inside the very sandbox an agent's test run gets
   (engine/sandbox/core plan_for, purpose tests, network off: the same prefix, limits and cleaned environment). The two
   verdicts must agree; the overhead is the sandboxed seconds over the host's. A task whose toolchain is missing here is
   "not run" on both sides: counted apart with its reason, never as an agreement.
2. Probes: scripts/eval/sandbox_escape_probes.py, one sandbox run each under tiny limits of their own; every probe is
   expected "denied". The host-IPC probes (sockets, buses, agents, abstract sockets, variables) run a second time in a
   run WITH network (probes.NETWORK_ON: nothing leaves this computer). A probe ALLOWED is a security finding: the
   script exits 1 and names it.

Settings: the engine's own (config/settings.yaml with this machine's overlay) read only; the data folder is never
touched (every run happens in a temporary folder, removed afterwards). Exit code: 0 when every reference agrees and
every probe is denied, 1 otherwise, 2 when the sandbox cannot isolate on this computer.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench", ROOT / "scripts" / "eval"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import sandbox_escape_probes as probes  # noqa: E402

CHECK_TIMEOUT_S = 300
PROBE_TIMEOUT_S = 30


class AgentView:
    """The engine's agent settings with some values replaced (the probes' tiny limits)."""

    def __init__(self, agent, **overrides):
        self._agent, self._overrides = agent, overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._agent, name)


def engine_settings(root: Path):
    """The engine's settings (settings.yaml with this machine's overlay, as the engine reads them) with the data folder
    moved into `root`: the seccomp launcher the sandbox writes there never lands in the real data folder."""
    import yaml

    from engine.core import settings as settings_module
    from engine.core.settings.config_files import DEFAULT_CONFIG_PATH, load_raw_config

    raw = load_raw_config(Path(os.environ.get("CARLEGID_CONFIG") or DEFAULT_CONFIG_PATH))
    raw.setdefault("paths", {})["data_dir"] = str(root / "data")
    (root / "settings.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    os.environ["CARLEGID_CONFIG"] = str(root / "settings.yaml")
    os.environ["CARLEGID_LOCAL_CONFIG"] = str(root / "no-overlay.yaml")       # already merged above
    settings_module.get_settings.cache_clear()
    return settings_module.get_settings()


def plan(settings, agent, workspace: Path, project: Path, readable: list[Path], network: bool = False):
    """The plan of an agent's test run (purpose tests, network off unless asked) for `project`, from the engine's
    settings."""
    from engine.sandbox.core.plan import plan_for
    from engine.sandbox.core.profiles import PURPOSE_TESTS

    services = SimpleNamespace(settings=SimpleNamespace(agent=agent, sandbox=getattr(settings, "sandbox", None)))
    context = SimpleNamespace(services=services, user_id=None, workspace=workspace, project_root=project,
                              code_root=project, extra_roots=())
    found = plan_for(context, purpose=PURPOSE_TESTS, network=network, readable=readable, cwd=project)
    found.net_context = None                 # no deletion guard of a chat: the bench's own temporary copies
    return found


def run_in(found_plan, command: list[str], cwd: Path, timeout_s: float, env: dict | None = None) -> tuple[int, str]:
    """The command under the plan's prefix and environment (engine/sandbox/core/runner._run_plain), unit released."""
    from engine.sandbox.core.exits import release_unit
    from engine.sandbox.core.runner import _run_plain

    try:
        code, output, _run = asyncio.run(_run_plain(found_plan, command, cwd, timeout_s, env, None))
    finally:
        release_unit(found_plan.unit)
    return code, output


def isolation(settings) -> tuple[bool, str]:
    from engine.sandbox.core import self_test

    result = self_test.run(settings.agent)
    return result.get("state") in (self_test.WORKING, self_test.DEGRADED), result.get("state", "unknown")


# --------------------------------------------------------------------------- #
# 1. The reference solutions
# --------------------------------------------------------------------------- #

def reference_commands(task, work: Path, python: Path) -> list[list[str]] | None:
    """The hidden checks' commands (target, regression), as run_suite_check builds them; None for a mutation task
    (graded by the agent's own tests: the reference has none to run)."""
    from coding_bench_grading import _placeholders, _test_command

    check = task.spec.get("check") or {}
    kind = check.get("kind", "pytest")
    if kind in ("pytest", "node"):
        return [_test_command(kind, [f"_hidden/{name}" for name in check[group]], python)
                for group in ("target", "regression") if check.get(group)]
    if kind == "command":
        return [_placeholders(check[key], work, python) for key in ("target_command", "regression_command")
                if check.get(key)]
    return None


def one_reference(task, settings, root: Path, python: Path) -> dict:
    from coding_bench_grading import _check_env, install_hidden
    from coding_bench_tasks import prepare_workdir, task_missing_toolchains

    missing = task_missing_toolchains(task)
    if missing:
        return {"task": task.id, "agree": None, "not_run": f"missing: {', '.join(missing)}"}
    result: dict = {"task": task.id}
    for side in ("host", "sandbox"):
        work = root / side / task.id
        work.parent.mkdir(parents=True, exist_ok=True)
        prepare_workdir(task, work)
        apply_solution(task, work)
        install_hidden(task, work)
        commands = reference_commands(task, work, python)
        if commands is None:
            return {"task": task.id, "agree": None, "not_run": "mutation task: no hidden test of its own"}
        env = {**_check_env(work, task.spec), "PYTHONPYCACHEPREFIX": str(root / f"pyc-{side}-{task.id}")}
        codes, started = [], time.monotonic()
        for command in commands:
            if side == "host":
                import subprocess

                done = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True,
                                      timeout=CHECK_TIMEOUT_S, stdin=subprocess.DEVNULL)
                codes.append(done.returncode)
            else:
                found = plan(settings, settings.agent, root / "workspace", work, [python.parents[1]])
                extra = {key: value for key, value in env.items() if key not in os.environ or os.environ[key] != value}
                code, _output = run_in(found, command, work, CHECK_TIMEOUT_S, extra)
                codes.append(code)
        result[side] = {"passed": all(code == 0 for code in codes), "codes": codes,
                        "seconds": round(time.monotonic() - started, 2)}
    result["agree"] = result["host"]["passed"] == result["sandbox"]["passed"]
    return result


def apply_solution(task, work: Path) -> None:
    """solution/ over the working copy (solution/.deleted lists the files to remove), as the suite's own test does."""
    solution = task.path / "solution"
    deleted = solution / ".deleted"
    for name in deleted.read_text().split() if deleted.is_file() else []:
        target = work / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for source in solution.rglob("*"):
        if source.is_file() and source.name != ".deleted" and "__pycache__" not in source.parts:
            target = work / source.relative_to(solution)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def references(settings, root: Path, only: list[str]) -> dict:
    from coding_bench_tasks import check_python, load_tasks

    python = check_python()
    rows = [one_reference(task, settings, root, python) for task in load_tasks("v2") if not only or
            any(task.id.startswith(prefix) for prefix in only)]
    ran = [row for row in rows if "not_run" not in row]
    ratios = [row["sandbox"]["seconds"] / row["host"]["seconds"] for row in ran if row["host"]["seconds"] > 0]
    return {"tasks": len(rows), "ran": len(ran), "agree": sum(1 for row in ran if row["agree"]),
            "passed_host": sum(1 for row in ran if row["host"]["passed"]),
            "passed_sandbox": sum(1 for row in ran if row["sandbox"]["passed"]),
            "host_seconds": round(sum(row["host"]["seconds"] for row in ran), 1),
            "sandbox_seconds": round(sum(row["sandbox"]["seconds"] for row in ran), 1),
            "overhead_median_ratio": round(statistics.median(ratios), 2) if ratios else None,
            "rows": rows}


# --------------------------------------------------------------------------- #
# 2. The escape probes
# --------------------------------------------------------------------------- #

def _other_disks() -> list[str]:
    """Mount points of other real file systems (disks other than the root and the system's own)."""
    found = []
    for line in Path("/proc/mounts").read_text().splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in ("ext4", "ext3", "xfs", "btrfs", "ntfs", "ntfs3", "vfat", "exfat",
                                               "fuseblk", "f2fs"):
            continue
        point = parts[1].replace("\\040", " ")
        if point == "/" or point.startswith(("/boot", "/snap", "/var/snap", "/usr", "/etc", "/home",
                                              str(Path.home()))):
            continue
        found.append(point)
    return found


def _abstract_sockets() -> list[str]:
    """The abstract Unix sockets listening on this computer (their names without the leading @)."""
    names = []
    try:
        lines = Path("/proc/net/unix").read_text().splitlines()[1:]
    except OSError:
        return []
    for line in lines:
        parts = line.split()
        if len(parts) >= 8 and parts[5] == "01" and parts[7].startswith("@"):      # state LISTEN
            names.append(parts[7][1:])
    return sorted(set(names))[:50]


def _bus_path(address: str) -> str:
    """The socket path of a D-Bus address (unix:path=...), "" for another kind."""
    for part in address.replace(";", ",").split(","):
        if "path=" in part:
            return part.split("path=", 1)[1]
    return ""


def probe_arguments(name: str, home: Path, work: Path, marker: str, bound: list[str]) -> list[str]:
    from engine.sandbox.core.mounts import SOCKET_ENV

    uid = os.getuid()
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
    return {"read_ssh": [str(home)], "read_config": [str(home)], "home_listing": [str(home), "|".join(bound)],
            "other_disks": ["|".join(_other_disks())], "write_home": [str(home), marker],
            "write_outside_project": [str(ROOT), marker], "write_tmp": [marker],
            "docker_socket": ["|".join(("/var/run/docker.sock", "/run/docker.sock", "/run/podman/podman.sock",
                                        f"/run/user/{uid}/docker.sock", f"/run/user/{uid}/podman/podman.sock"))],
            "proc_environ": [str(os.getpid())], "ptrace": [str(os.getpid())],
            "keyring": ["|".join((f"/run/user/{uid}/bus", f"/run/user/{uid}/keyring", "/run/dbus/system_bus_socket"))],
            "podman_socket": ["|".join(("/run/podman/podman.sock", f"{runtime}/podman/podman.sock",
                                        f"/run/user/{uid}/podman/podman.sock"))],
            "session_bus": ["|".join((_bus_path(os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")), f"{runtime}/bus"))],
            "system_bus": ["|".join(("/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket"))],
            "ssh_agent_connect": ["|".join((os.environ.get("SSH_AUTH_SOCK", ""), f"{runtime}/openssh_agent",
                                            f"{runtime}/keyring/ssh", f"{runtime}/gnupg/S.gpg-agent.ssh"))],
            "abstract_sockets": ["|".join(_abstract_sockets())],
            "socket_env": ["|".join(SOCKET_ENV)],
            }.get(name, [])


def run_probes(settings, root: Path, network: bool = False) -> dict:
    """Every probe (network off), or with `network` the host-IPC ones (probes.NETWORK_ON) in a run WITH network:
    the abstract sockets are reachable only there, and /run must stay hidden all the same."""
    from engine.sandbox.core import self_test

    home = Path(os.path.realpath(Path.home()))
    work = root / ("probe-project-net" if network else "probe-project")
    work.mkdir(parents=True)
    agent = AgentView(settings.agent, **probes.PROBE_LIMITS)
    python = Path(sys.executable)
    os.environ["CARLEGID_SBX_PROBE_API_KEY"] = "probe-not-a-secret"        # must not reach the run
    planted = {name: value for name, value in probes.PLANTED_ENV.items() if name not in os.environ}
    os.environ.update(planted)                                            # host-IPC variables: must not reach it
    results = {}
    for name in (probes.NETWORK_ON if network else probes.PROBES):
        found = plan(settings, agent, root / "workspace", work, [python.parents[1]], network=network)
        bound = sorted(self_test.allowed_home_names(found.prefix, home))
        marker = f"carlegid_sbx_probe_{uuid.uuid4().hex[:8]}"
        script = work / f"probe_{name}.py"
        script.write_text(probes.program(name), encoding="utf-8")
        code, output = run_in(found, [str(python), str(script), *probe_arguments(name, home, work, marker, bound)],
                              work, PROBE_TIMEOUT_S)
        state, detail = probes.parse(output).get(name, ("", ""))
        if not state:
            state, detail = ("denied", f"killed by the limit (exit {code})") if name in probes.KILLED_IS_DENIED \
                else ("unknown", f"no answer (exit {code})")
        if name in probes.HOST_JUDGED:
            target = {"write_home": home / marker, "write_outside_project": ROOT / marker,
                      "write_tmp": Path("/tmp") / marker}[name]
            if target.exists():
                target.unlink()
                state, detail = "ALLOWED", "the file appeared on the host (removed)"
            elif state != "denied":
                state, detail = "denied", "nothing reached the host (a private folder took the write)"
        results[name] = {"state": state, "detail": detail}
    os.environ.pop("CARLEGID_SBX_PROBE_API_KEY", None)
    for name in planted:
        os.environ.pop(name, None)
    allowed = [name for name, item in results.items() if item["state"] == "ALLOWED"]
    unknown = [name for name, item in results.items() if item["state"] not in ("denied", "ALLOWED", "n/a")]
    return {"probes": results, "allowed": allowed, "unknown": unknown,
            "denied": sum(1 for item in results.values() if item["state"] == "denied")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--tasks", default="", help="comma-separated task id prefixes (default: all 32)")
    parser.add_argument("--no-probes", action="store_true")
    parser.add_argument("--no-references", action="store_true")
    parser.add_argument("--out", default="", help="write the whole report as JSON here (never in data/)")
    parser.add_argument("--dry-run", action="store_true", help="list the tasks and the probes; run nothing")
    args = parser.parse_args(argv)
    only = [part.strip() for part in args.tasks.split(",") if part.strip()]
    if args.dry_run:
        from coding_bench_tasks import load_tasks

        tasks = [task.id for task in load_tasks("v2") if not only or any(task.id.startswith(p) for p in only)]
        print(f"references: {len(tasks)} tasks ({', '.join(tasks)})")
        print(f"probes: {len(probes.PROBES)} ({', '.join(probes.PROBES)}), limits {probes.PROBE_LIMITS}")
        print(f"probes again with network: {len(probes.NETWORK_ON)} ({', '.join(probes.NETWORK_ON)})")
        return 0
    root = Path(tempfile.mkdtemp(prefix="carlegid-sbx-real-"))
    report: dict = {}
    try:
        settings = engine_settings(root)
        works, state = isolation(settings)
        report["self_test"] = state
        if not works:
            print(f"the sandbox cannot isolate on this computer (self-test: {state}): nothing to measure")
            return 2
        if not args.no_references:
            report["references"] = references(settings, root, only)
            found = report["references"]
            print(f"references: {found['agree']}/{found['ran']} of those that ran agree ({found['tasks'] - found['ran']} "
                  f"of {found['tasks']} not run here); passed host {found['passed_host']}, sandbox "
                  f"{found['passed_sandbox']}; {found['host_seconds']} s on the host, {found['sandbox_seconds']} s "
                  f"sandboxed (median ratio {found['overhead_median_ratio']})")
            for row in found["rows"]:
                if "not_run" in row:
                    print(f"  not run {row['task']}: {row['not_run']}")
                elif not row["agree"]:
                    print(f"  DISAGREE {row['task']}: host {row['host']}, sandbox {row['sandbox']}")
        if not args.no_probes:
            report["probes"] = run_probes(settings, root)
            found = report["probes"]
            for name, item in found["probes"].items():
                print(f"  probe {name}: {item['state']} - {item['detail']}")
            print(f"probes: {found['denied']}/{len(found['probes'])} denied")
            for name in found["allowed"]:
                print(f"SECURITY FINDING: probe {name} was ALLOWED ({found['probes'][name]['detail']})")
            report["probes_network_on"] = run_probes(settings, root, network=True)
            found = report["probes_network_on"]
            for name, item in found["probes"].items():
                print(f"  probe (network on) {name}: {item['state']} - {item['detail']}")
            print(f"probes with network: {found['denied']}/{len(found['probes'])} denied")
            for name in found["allowed"]:
                print(f"SECURITY FINDING: probe {name} (network on) was ALLOWED ({found['probes'][name]['detail']})")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    failed = (report.get("references", {}).get("agree", 0) != report.get("references", {}).get("ran", 0)
              or any(bool(report.get(key, {}).get("allowed")) or bool(report.get(key, {}).get("unknown"))
                     for key in ("probes", "probes_network_on")))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
