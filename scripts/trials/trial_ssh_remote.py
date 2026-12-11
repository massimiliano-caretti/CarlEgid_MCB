"""
Trial cpu-ssh-remote (CPU lane, PC-3.3): a remote folder over SSH against a real OpenSSH server, replacing "the second
PC" (owner, 2026-12-11). The stand-in is lscr.io/linuxserver/openssh-server with python3 and bubblewrap added (a
derived image built by `plan_cpu_extra.py --prepare`, about 110 MB), on 127.0.0.1:8790-8796, user "trial", password
login off, removed at the end.

Made here: an ed25519 key for the trial (its public half given to the server, its private half used as CarlEgid's own
key, data/secrets/remote_ssh_127.0.0.1 of the live check's data folder: never the owner's keys or agent), the folder
/config/project with a file, and the server's key fingerprint (read inside the container, compared with what the
binding shows). The live check (tests/integration/trials_live/test_live_ssh.py) binds a chat through the routes and
the terminal client's own code (`carlegid chat --remote`), checks the host-key step, the remote sandbox detection,
a command, a write, a read and a listing over SSH, and unbinds.
What it cannot show: another operating system on the far side, a slow or lossy network, a jump host, the owner's
~/.ssh/config aliases; the sandbox there is whatever the container allows (bubblewrap inside a rootless container
usually cannot make its namespaces: then "none", said as not isolated).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-ssh-remote"
TARGETS = ["tests/integration/trials_live/test_live_ssh.py"]
CHECKS: dict[str, tuple[str, ...]] = {}         # PC-3.3 has no default-off switch: remote_workspace.hosts is empty
USER, FOLDER = "trial", "/config/project"


def make_key(folder: Path, run=subprocess.run) -> tuple[Path, str]:
    """(private key file, public key line) of a new ed25519 key without passphrase, for this trial only."""
    folder.mkdir(parents=True, exist_ok=True)
    key = folder / "trial_ed25519"
    for path in (key, key.with_suffix(".pub")):
        path.unlink(missing_ok=True)
    done = run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "carlegid-trial", "-f", str(key)],
               capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError(f"ssh-keygen: {done.stderr.strip()[-200:]}")
    return key, key.with_suffix(".pub").read_text(encoding="utf-8").strip()


def sshd_ready(running: standins.Running) -> bool:
    """The server's own sshd answers on its port inside the container (the host port opens before it)."""
    done = running.exec("sh", "-c", "ls /config/ssh_host_keys/ssh_host_ed25519_key.pub >/dev/null 2>&1 && "
                                    "pgrep -x sshd.pam >/dev/null 2>&1 || pgrep sshd >/dev/null 2>&1", timeout=20)
    if done.returncode != 0:
        return False
    scan = subprocess.run(["ssh-keyscan", "-T", "3", "-t", "ed25519", "-p", str(running.port), "127.0.0.1"],
                          capture_output=True, text=True, timeout=20)
    return "ssh-ed25519" in scan.stdout


def provision(out: Path):
    def apply(running: standins.Running) -> dict:
        made = running.exec("sh", "-c", f"mkdir -p {FOLDER} && printf 'print(\"remote\")\\n' > {FOLDER}/main.py && "
                                        f"chown -R {USER}: {FOLDER} 2>/dev/null || chown -R 1000:1000 {FOLDER}",
                            timeout=30)
        if made.returncode != 0:
            raise RuntimeError(f"the remote folder: {made.stderr.strip()[-200:]}")
        printed = running.exec("ssh-keygen", "-l", "-E", "sha256", "-f", "/config/ssh_host_keys/ssh_host_ed25519_key.pub",
                               timeout=20)
        words = printed.stdout.split()
        if printed.returncode != 0 or len(words) < 2 or not words[1].startswith("SHA256:"):
            raise RuntimeError(f"the server's key fingerprint: {printed.stderr.strip()[-200:]}")
        return {"host": "127.0.0.1", "user": USER, "folder": FOLDER, "key_file": str(out / "trial_ed25519"),
                "fingerprint": words[1], "report": str(out / "remote.json")}
    return apply


def isolation_numbers(out: Path):
    def more(outcomes: dict) -> tuple[list, dict, list]:
        try:
            found = json.loads((out / "remote.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [], {}, []
        isolation = found.get("isolation") or {}
        return [], {"remote_sandbox": isolation.get("kind"), "remote_found": isolation.get("found"),
                    "remote_line": found.get("describe")}, []
    return more


def main(argv: list[str] | None = None) -> int:
    args = standins.trial_parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.finish_on_sigterm()
    _, public = make_key(args.out)

    def running(item, ready=None):
        return standins.Running(item, env={"PUBLIC_KEY": public}, ready=ready)

    return standins.run_trial(TRIAL, standins.SSH, TARGETS, CHECKS, args.facts, args.out, provision=provision(args.out),
                              ready=sshd_ready, python=args.python, running=running, more=isolation_numbers(args.out))


if __name__ == "__main__":
    sys.exit(main())
