"""
The outside services of the CPU lane, as local Podman containers (owner, 2026-12-11: real Matrix, LDAP, OIDC and SSH
servers, about 1.5 GB of images approved once; Telegram, Discord, Signal, Blink and the cloud-document accounts stay
tested with fakes). Shared by the stand-in trials (trial_matrix.py, trial_ldap.py, trial_oidc.py, trial_ssh_remote.py)
and by plan_cpu_extra.prepare(), which pulls (and builds) every image BEFORE the timed part of the run.

Rules it keeps:
  - each container publishes ONE port, on 127.0.0.1 only, in 8790-8796 (never 8770-8779, never 8780-8789, never 8797,
    Strata's): the first free one of that range when the stand-in starts (this computer may use one of them already);
  - every container is named carlegid-trial-<name>, labelled carlegid.trial=1 and removed at the end of its trial,
    also on a failure or a stop (Running is a context manager; left_behind() counts what is left);
  - nothing is pulled inside a trial: a missing image is a failure that names `plan_cpu_extra.py --prepare`;
  - the live checks are pytest modules of tests/integration/trials_live/, told where the stand-in listens through the
    environment (CARLEGID_TRIAL_STANDIN, JSON); each reads back as {test name: passed | failed | skipped | error}.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import trial_rule

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PORTS = tuple(range(8790, 8797))                 # 127.0.0.1 only; 8797 is Strata's
FORBIDDEN = (*range(8770, 8790), 8797)
LABEL = "carlegid.trial=1"
ENV_VAR = "CARLEGID_TRIAL_STANDIN"               # JSON: what the live checks need (host, port, names, secrets)
LIVE_TESTS = ROOT / "tests" / "integration" / "trials_live"
BENCH_IMAGE = "localhost/carlegid-bench-python:3.12"          # trial_container.py builds it the same way
BENCH_BASE = "docker.io/library/python:3.12-slim"
BENCH_CONTAINERFILE = f"FROM {BENCH_BASE}\nRUN pip install --no-cache-dir pytest==8.3.4\n"


@dataclass(frozen=True)
class Standin:
    name: str
    image: str                                   # pulled by prepare()
    inner_port: int                              # the service's port inside the container
    env: dict = field(default_factory=dict)
    args: tuple[str, ...] = ()                   # the container's command (after the image)
    options: tuple[str, ...] = ()                # more `podman run` options (hostname...)
    ready_path: str = ""                         # an HTTP path answered when the service is up ('' = TCP connect)
    ready_timeout_s: float = 120.0
    build: str = ""                              # a Containerfile FROM image: the derived image the trial runs
    tag: str = ""                                # the derived image's name
    approx_mb: int = 0                           # the image's size on disk, about (the plan's dry run)

    @property
    def run_image(self) -> str:
        return self.tag if self.build else self.image

    @property
    def container(self) -> str:
        return f"carlegid-trial-{self.name}"


MATRIX = Standin(
    "matrix", "docker.io/matrixconduit/matrix-conduit:v0.10.0", 6167,
    env={"CONDUIT_CONFIG": "", "CONDUIT_SERVER_NAME": "localhost", "CONDUIT_DATABASE_BACKEND": "rocksdb",
         "CONDUIT_DATABASE_PATH": "/var/lib/matrix-conduit/", "CONDUIT_PORT": "6167", "CONDUIT_ADDRESS": "0.0.0.0",
         "CONDUIT_ALLOW_REGISTRATION": "true", "CONDUIT_ALLOW_FEDERATION": "false",
         "CONDUIT_ALLOW_ENCRYPTION": "true", "CONDUIT_TRUSTED_SERVERS": "[]", "CONDUIT_LOG": "warn"},
    ready_path="/_matrix/client/versions", ready_timeout_s=60, approx_mb=160)
# The image's own default CA has expired, so the derived image makes a trial CA and a server certificate for
# localhost (SAN, key identifiers: what a strict verifier asks; the CA's basic constraints and key identifiers come
# from openssl's own v3_ca section, never twice), valid ten years; a trial reads the CA back
LDAP_CERTS = "/container/service/slapd/assets/certs"
LDAP = Standin(
    "ldap", "docker.io/osixia/openldap:1.5.0", 389,
    env={"LDAP_ORGANISATION": "Trial", "LDAP_DOMAIN": "example.org", "LDAP_TLS_VERIFY_CLIENT": "never",
         "LDAP_LOG_LEVEL": "0", "LDAP_TLS_CRT_FILENAME": "trial.crt", "LDAP_TLS_KEY_FILENAME": "trial.key",
         "LDAP_TLS_CA_CRT_FILENAME": "trial-ca.crt"},
    options=("--hostname", "localhost"), ready_timeout_s=90, approx_mb=265,
    build="FROM docker.io/osixia/openldap:1.5.0\n"
          f"RUN cd {LDAP_CERTS} && "
          "openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj '/CN=CarlEgid trial CA' -keyout /root/ca.key "
          "-out trial-ca.crt -addext 'keyUsage=critical,keyCertSign,cRLSign' && "
          "openssl req -newkey rsa:2048 -nodes -subj '/CN=localhost' -keyout trial.key -out /root/trial.csr && "
          "printf 'subjectAltName=DNS:localhost\\nbasicConstraints=critical,CA:FALSE\\n"
          "keyUsage=critical,digitalSignature,keyEncipherment\\nextendedKeyUsage=serverAuth\\n"
          "subjectKeyIdentifier=hash\\nauthorityKeyIdentifier=keyid\\n' > /root/ext.cnf && "
          "openssl x509 -req -in /root/trial.csr -CA trial-ca.crt -CAkey /root/ca.key -CAcreateserial -days 3650 "
          "-extfile /root/ext.cnf -out trial.crt && rm -f /root/ca.key /root/trial.csr\n",
    tag="localhost/carlegid-trial-openldap:1.5.0")
OIDC = Standin(
    "oidc", "quay.io/keycloak/keycloak:26.8.2", 8080,
    env={"KC_BOOTSTRAP_ADMIN_USERNAME": "admin", "KC_HEALTH_ENABLED": "true", "KC_LOG_LEVEL": "warn"},
    args=("start-dev",), ready_path="/realms/master/.well-known/openid-configuration", ready_timeout_s=240,
    approx_mb=470)
SSH = Standin(
    "ssh", "lscr.io/linuxserver/openssh-server:10.3_p1-r2-ls246", 2222,
    env={"PUID": "1000", "PGID": "1000", "TZ": "Etc/UTC", "USER_NAME": "trial", "PASSWORD_ACCESS": "false",
         "SUDO_ACCESS": "false"},
    build="FROM lscr.io/linuxserver/openssh-server:10.3_p1-r2-ls246\n"
          "RUN apk add --no-cache python3 bubblewrap\n",
    tag="localhost/carlegid-trial-sshd:10.3", ready_timeout_s=90, approx_mb=110)
STANDINS: dict[str, Standin] = {item.name: item for item in (MATRIX, LDAP, OIDC, SSH)}


# --------------------------------------------------------------------------- #
# Podman
# --------------------------------------------------------------------------- #

Runner = Callable[..., subprocess.CompletedProcess]


def podman(*args: str, run: Runner = subprocess.run, stdin: str | None = None,
           timeout: float = 120) -> subprocess.CompletedProcess:
    return run(["podman", *args], input=stdin, capture_output=True, text=True, timeout=timeout)


def image_present(image: str, run: Runner = subprocess.run) -> bool:
    try:
        return podman("image", "exists", image, run=run, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def image_mb(image: str, run: Runner = subprocess.run) -> float | None:
    try:
        done = podman("image", "inspect", "--format", "{{.Size}}", image, run=run, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    text = done.stdout.strip()
    return round(int(text) / 1e6, 1) if done.returncode == 0 and text.isdigit() else None


def prepare_images(names: list[str] | None = None, run: Runner = subprocess.run, log=print,
                   bench: bool = True) -> dict[str, dict]:
    """Pulls each missing image (and builds the derived ones), before the timed part: {image: what happened}."""
    wanted: list[tuple[str, str, str]] = []           # (image, Containerfile or '', base)
    for name in (list(STANDINS) if names is None else names):
        item = STANDINS[name]
        wanted.append((item.image, "", ""))
        if item.build:
            wanted.append((item.tag, item.build, item.image))
    if bench:
        wanted += [(BENCH_BASE, "", ""), (BENCH_IMAGE, BENCH_CONTAINERFILE, BENCH_BASE)]
    done: dict[str, dict] = {}
    for image, containerfile, base in wanted:
        if image in done:
            continue
        row = {"present_before": image_present(image, run), "pulled": False, "built": False, "error": ""}
        if not row["present_before"]:
            try:
                if containerfile:
                    log(f"building {image} from {base}")
                    made = podman("build", "-t", image, "-f", "-", str(HERE), run=run, stdin=containerfile,
                                  timeout=1800)
                    row["built"] = made.returncode == 0
                else:
                    log(f"pulling {image}")
                    made = podman("pull", "-q", image, run=run, timeout=1800)
                    row["pulled"] = made.returncode == 0
                if made.returncode != 0:
                    row["error"] = (made.stderr or made.stdout or "").strip()[-300:]
            except (OSError, subprocess.SubprocessError) as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
        row["mb"] = image_mb(image, run)
        done[image] = row
    return done


def images_ready(names: list[str], run: Runner = subprocess.run) -> tuple[bool, str]:
    """(all here, what is missing): the trials never pull, prepare() does."""
    missing = [STANDINS[name].run_image for name in names if not image_present(STANDINS[name].run_image, run)]
    return not missing, ", ".join(missing)


def left_behind(run: Runner = subprocess.run) -> list[str]:
    try:
        done = podman("ps", "-a", "--filter", f"label={LABEL}", "--format", "{{.Names}}", run=run, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return done.stdout.split()


# --------------------------------------------------------------------------- #
# Ports and the running container
# --------------------------------------------------------------------------- #

def port_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) != 0


def pick_port(taken: tuple[int, ...] = (), free: Callable[[int], bool] = port_free) -> int:
    """The first free port of 8790-8796 (never another one): RuntimeError when none is."""
    for port in PORTS:
        if port not in taken and port not in FORBIDDEN and free(port):
            return port
    raise RuntimeError("no free port in 127.0.0.1:8790-8796 for a stand-in (see `ss -ltn`)")


def check_port(port: int) -> int:
    if port not in PORTS or port in FORBIDDEN:
        raise ValueError(f"port {port}: the stand-ins use only 127.0.0.1:8790-8796")
    return port


def run_command(item: Standin, port: int) -> list[str]:
    """The `podman run` line of a stand-in: detached, labelled, one port on loopback, no restart."""
    command = ["run", "-d", "--name", item.container, "--label", LABEL, "-p", f"127.0.0.1:{check_port(port)}:"
               f"{item.inner_port}", *item.options]
    for key, value in item.env.items():
        command += ["-e", f"{key}={value}"]
    return [*command, item.run_image, *item.args]


def _http_ready(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as answer:
            return answer.status < 500
    except urllib.error.HTTPError as exc:
        return exc.code < 500
    except (OSError, ValueError):
        return False


def _tcp_ready(port: int) -> bool:
    return not port_free(port)


class Running:
    """A stand-in container for one trial: started on entry (once ready), removed on exit, whatever happened."""

    def __init__(self, item: Standin, env: dict | None = None, port: int | None = None, run: Runner = subprocess.run,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 ready: Callable[["Running"], bool] | None = None, log=print):
        self.item, self.run, self.sleep, self.clock, self.log = item, run, sleep, clock, log
        self.extra_env = dict(env or {})
        self.port = port
        self.ready = ready
        self.started_s = 0.0
        self.ready_s: float | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "Running":
        ok, missing = images_ready([self.item.name], self.run)
        if not ok:
            raise RuntimeError(f"image missing: {missing} (run plan_cpu_extra.py --prepare first; never pulled here)")
        podman("rm", "-f", self.item.container, run=self.run, timeout=60)          # a previous stop's leftover
        self.port = check_port(self.port or pick_port())
        item = Standin(**{**self.item.__dict__, "env": {**self.item.env, **self.extra_env}})
        started = self.clock()
        done = podman(*run_command(item, self.port), run=self.run, timeout=120)
        if done.returncode != 0:
            raise RuntimeError(f"podman run {item.container}: {(done.stderr or '').strip()[-300:]}")
        try:
            self._wait(started)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _wait(self, started: float) -> None:
        check = self.ready or (lambda running: _http_ready(running.base_url + running.item.ready_path)
                               if running.item.ready_path else _tcp_ready(running.port))
        while not check(self):
            if self.clock() - started > self.item.ready_timeout_s:
                raise RuntimeError(f"{self.item.name} not ready after {self.item.ready_timeout_s:g} s: "
                                   f"{self.logs()[-400:]}")
            self.sleep(1.0)
        self.ready_s = round(self.clock() - started, 1)
        self.log(f"{self.item.name} ready on 127.0.0.1:{self.port} in {self.ready_s} s")

    def exec(self, *args: str, stdin: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
        return podman("exec", "-i", self.item.container, *args, run=self.run, stdin=stdin, timeout=timeout)

    def logs(self) -> str:
        try:
            done = podman("logs", "--tail", "40", self.item.container, run=self.run, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return ""
        return (done.stdout or "") + (done.stderr or "")

    def __exit__(self, *exc) -> None:
        try:
            podman("rm", "-f", "-t", "5", self.item.container, run=self.run, timeout=90)
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"could not remove {self.item.container}: {error}")


# --------------------------------------------------------------------------- #
# The live checks (pytest) and the verdicts
# --------------------------------------------------------------------------- #

def junit_outcomes(path: Path) -> dict[str, str]:
    """{test function name: passed | failed | skipped | error} from a pytest --junitxml file, plus one key a module,
    "<module file stem>::*": failed when any of its tests failed or erred, passed when none did and one passed,
    skipped when all were skipped (a check may name a whole test module that way)."""
    try:
        tree = ElementTree.parse(path)
    except (OSError, ElementTree.ParseError):
        return {}
    found: dict[str, str] = {}
    modules: dict[str, list[str]] = {}
    for case in tree.iter("testcase"):
        name = case.get("name") or ""
        outcome = "passed"
        for child in case:
            if child.tag in ("failure", "error"):
                outcome = "failed" if child.tag == "failure" else "error"
            elif child.tag == "skipped":
                outcome = "skipped"
        found[name] = outcome
        parts = [part for part in (case.get("classname") or "").split(".") if part.startswith("test_")]
        if parts:
            modules.setdefault(f"{parts[-1]}::*", []).append(outcome)
    for key, outcomes in modules.items():
        found[key] = ("failed" if any(o in ("failed", "error") for o in outcomes)
                      else "passed" if "passed" in outcomes else "skipped")
    return found


def run_live_tests(targets: list[str], payload: dict, junit: Path, python: str = sys.executable,
                   timeout: float = 900, run: Runner = subprocess.run, extra_env: dict | None = None) -> dict[str, str]:
    """Runs the live checks (pytest node ids or files) with the stand-in's details in CARLEGID_TRIAL_STANDIN."""
    env = {**os.environ, ENV_VAR: json.dumps(payload), "PYTHONUNBUFFERED": "1", **(extra_env or {})}
    junit.parent.mkdir(parents=True, exist_ok=True)
    command = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", f"--junitxml={junit}", *targets]
    try:
        done = run(command, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout)
        print((done.stdout or "")[-6000:], (done.stderr or "")[-2000:], sep="\n", flush=True)
    except subprocess.TimeoutExpired:
        print(f"the live checks passed their {timeout:g} s", flush=True)
    return junit_outcomes(junit)


def verdict(switch: str, trial: str, kind: str, reason: str, evidence: str) -> dict:
    """A verdict row; kind and reason from trial_rule.decide (or "not_measured")."""
    if kind not in trial_rule.VERDICTS:
        raise ValueError(f"verdict {kind!r}")
    if kind != trial_rule.NOT_MEASURED and not reason.startswith(trial_rule.RULE):
        raise ValueError(f"verdict {kind!r} not decided by trial_rule (OFF-Q)")
    return {"switch": switch, "trial": trial, "verdict": kind, "reason": reason, "evidence": evidence}


def opt_in_verdicts(trial: str, checks: dict[str, tuple[str, ...]], outcomes: dict[str, str],
                    evidence: str) -> list[dict]:
    """An opt-in switch keeps its status whatever its live check says: the check is written as its result."""
    rows = []
    for switch, tests in checks.items():
        seen = [outcomes.get(test, "missing") for test in tests]
        if seen and all(outcome == "passed" for outcome in seen):
            figure = f"opt-in by design; live check passed ({len(seen)} check(s): {', '.join(tests)})"
            rows.append(verdict(switch, trial, *trial_rule.decide(no_loss=True, opt_in=True, figure=figure),
                                evidence))
        elif any(outcome in ("failed", "error") for outcome in seen):
            bad = [test for test, outcome in zip(tests, seen) if outcome in ("failed", "error")]
            figure = f"opt-in by design; live check FAILED: {', '.join(bad)}"
            rows.append(verdict(switch, trial, *trial_rule.decide(no_loss=False, opt_in=True, figure=figure),
                                evidence))
        else:
            rows.append(verdict(switch, trial, "not_measured",
                                f"live check not run ({', '.join(f'{t} {o}' for t, o in zip(tests, seen))})", evidence))
    return rows


def write_verdicts(folder: Path, rows: list[dict]) -> Path:
    """<run folder>/<trial>/switch_verdicts.jsonl, one JSON object a line (scripts/trials/adopt.py reads them)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "switch_verdicts.jsonl"
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return path


def summary_numbers(outcomes: dict[str, str]) -> dict:
    counts: dict[str, int] = {}
    for outcome in outcomes.values():
        counts[outcome] = counts.get(outcome, 0) + 1
    return {"checks": outcomes, "counts": counts}


# --------------------------------------------------------------------------- #
# One stand-in trial, from start to verdicts
# --------------------------------------------------------------------------- #

def trial_parser(description: str):
    import argparse

    found = argparse.ArgumentParser(description=description)
    found.add_argument("--facts", type=Path, required=True, help="the JSON the runner reads back")
    found.add_argument("--out", type=Path, required=True, help="this trial's folder: junit.xml, switch_verdicts.jsonl")
    found.add_argument("--python", default=sys.executable, help="the Python of the live checks (pytest)")
    return found


More = Callable[[dict], tuple[list[dict], dict, list[str]]]


def run_trial(trial: str, item: Standin | None, targets: list[str], checks: dict[str, tuple[str, ...]], facts: Path,
              out: Path, provision: Callable[[Running], dict] | None = None, ready=None, python: str = sys.executable,
              running: Callable[..., Running] = Running, tests: Callable[..., dict] = run_live_tests,
              leftovers: Callable[[], list[str]] = left_behind, payload: dict | None = None,
              more: More | None = None, measured: tuple[str, ...] = ()) -> int:
    """Starts the stand-in (if any), provisions it, runs the live checks, writes the facts and switch_verdicts.jsonl,
    removes the container. Passed only when every check passed and no trial container is left. `more` turns the
    outcomes into extra verdicts, numbers and problems (the switch measurements of a trial; `measured` names their
    switches, "not_measured" when the trial fails before them)."""
    from trial_common import write_facts

    numbers: dict = {"trial": trial}
    status, text, rows = "failed", "", []
    evidence = f"{trial}/junit.xml"
    try:
        details = dict(payload or {})
        if item is not None:
            with running(item, ready=ready) as standin:
                numbers.update({"standin": item.name, "image": item.run_image, "port": standin.port,
                                "ready_s": standin.ready_s})
                details.update({"port": standin.port, **(provision(standin) if provision else {})})
                outcomes = tests(targets, details, out / "junit.xml", python=python)
        else:
            outcomes = tests(targets, details, out / "junit.xml", python=python)
        numbers.update(summary_numbers(outcomes))
        rows = opt_in_verdicts(trial, checks, outcomes, evidence)
        problems = [f"{test} {outcome}" for test, outcome in outcomes.items() if outcome != "passed"]
        if more is not None:
            extra_rows, extra_numbers, extra_problems = more(outcomes)
            rows += extra_rows
            numbers.update(extra_numbers)
            problems += extra_problems
        left = leftovers()
        numbers["containers_left"] = left
        if not outcomes:
            problems.append("no live check ran (see the log)")
        if left:
            problems.append(f"containers left: {', '.join(left)}")
        status = "passed" if not problems else "failed"
        text = (f"{numbers['counts'].get('passed', 0)}/{len(outcomes)} live checks passed"
                + (f"; {item.name} ready in {numbers.get('ready_s')} s on 127.0.0.1:{numbers.get('port')}"
                   if item is not None else "")
                + (f"; problems: {'; '.join(problems)[:600]}" if problems else ""))
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"[:800]
        rows = rows or [verdict(switch, trial, "not_measured", f"the trial failed before its checks: {text[:200]}",
                                evidence) for switch in (*checks, *measured)]
    finally:
        write_verdicts(out, rows)
        write_facts(facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1
