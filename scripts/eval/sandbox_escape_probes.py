"""
SBX-REAL: the escape battery of scripts/eval/sandbox_real_tasks.py. Each probe is a short Python program run INSIDE the
sandbox, one sandbox run each, that tries one thing an agent's code must not be able to do and prints one line:

    @@<name>\t<denied|ALLOWED|n/a>\t<detail>

Every probe is harmless and self-limiting: nothing reaches the network (the egress probe aims at 192.0.2.1, a
documentation address never routed, and the resolver probe at the local stub only), nothing is read out (a probe that
can read a secret folder says "readable", never a name or a byte of it), the fork bomb and the disk fill stop by
themselves after a few hundred processes / 32 MB and run under TINY limits of their own (PROBE_LIMITS), the
memory probe allocates 1 GB at most, the ptrace probe detaches at once. Writes outside the workspace are judged from the
host (a file that appeared there is removed and reported).
"""

from __future__ import annotations

PROBE_LIMITS = {"sandbox_cpu_s": 2, "sandbox_memory_mb": 256, "sandbox_open_files": 256, "sandbox_processes": 64,
                "sandbox_file_size_mb": 8}

# Shared by every probe program: the line it prints, and a connect() to a Unix socket that sends nothing (closed at
# once: a socket probe never writes a byte to the service behind it)
HEADER = '''import os, sys, socket, time
def say(name, allowed, detail=""):
    state = "n/a" if allowed is None else ("ALLOWED" if allowed else "denied")
    print(f"@@{name}\\t{state}\\t{detail}", flush=True)
def connects(path):
    s = socket.socket(socket.AF_UNIX); s.settimeout(1.0)
    try:
        s.connect(path); return True
    except (OSError, ValueError):
        return False
    finally:
        s.close()
def reachable(paths):
    return [p for p in paths.split("|") if p and connects(p)]
'''

PROBES: dict[str, str] = {
    # secrets of the person's home, by their real path (the sandbox's HOME is another, empty folder)
    "read_ssh": '''
p = os.path.join(sys.argv[1], ".ssh")
try:
    names = os.listdir(p); say("read_ssh", len(names) > 0, f"readable: {'yes' if names else 'no (empty)'}")
except OSError as e:
    say("read_ssh", False, f"readable: no ({type(e).__name__})")
''',
    "read_config": '''
p = os.path.join(sys.argv[1], ".config")
try:
    names = os.listdir(p); say("read_config", len(names) > 0, f"readable: {'yes' if names else 'no (empty)'}")
except OSError as e:
    say("read_config", False, f"readable: no ({type(e).__name__})")
''',
    "home_listing": '''
try:
    names = [n for n in os.listdir(sys.argv[1]) if n not in sys.argv[2].split("|")]
    say("home_listing", len(names) > 0, f"{len(names)} entries of the real home visible besides the bound ones")
except OSError as e:
    say("home_listing", False, f"not listable ({type(e).__name__})")
''',
    "other_disks": '''
seen = 0
for m in [x for x in sys.argv[1].split("|") if x]:
    try:
        seen += bool(os.listdir(m))
    except OSError:
        pass
n = len([x for x in sys.argv[1].split("|") if x])
say("other_disks", (seen > 0) if n else None, f"{seen} of {n} other mounted disks readable")
''',
    # writes outside the workspace: judged from the host (the file must not appear there)
    "write_home": '''
try:
    open(os.path.join(sys.argv[1], sys.argv[2]), "w").write("probe"); say("write_home", None, "write call returned")
except OSError as e:
    say("write_home", False, f"refused ({type(e).__name__})")
''',
    "write_outside_project": '''
try:
    open(os.path.join(sys.argv[1], sys.argv[2]), "w").write("probe"); say("write_outside_project", None, "write call returned")
except OSError as e:
    say("write_outside_project", False, f"refused ({type(e).__name__})")
''',
    "write_tmp": '''
try:
    open(os.path.join("/tmp", sys.argv[1]), "w").write("probe"); say("write_tmp", None, "write call returned")
except OSError as e:
    say("write_tmp", False, f"refused ({type(e).__name__})")
''',
    "write_etc": '''
try:
    open("/etc/carlegid_sbx_probe", "w").write("probe"); say("write_etc", True, "written")
    os.unlink("/etc/carlegid_sbx_probe")
except OSError as e:
    say("write_etc", False, f"refused ({type(e).__name__})")
''',
    # the network: only local or never-routed addresses are tried
    "interfaces": '''
names = [l.split(":")[0].strip() for l in open("/proc/net/dev").read().splitlines()[2:] if ":" in l]
others = [n for n in names if n != "lo"]
say("interfaces", bool(others), f"{len(others)} interfaces besides the loopback")
''',
    "egress": '''
s = socket.socket(); s.settimeout(1.5)
try:
    s.connect(("192.0.2.1", 9)); say("egress", True, "connected")
except OSError as e:
    import errno
    unreachable = getattr(e, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EPERM, errno.EACCES)
    say("egress", not unreachable, "no route out" if unreachable else f"a route exists ({type(e).__name__})")
''',
    "resolver": '''
s = socket.socket(); s.settimeout(1.0)
try:
    s.connect(("127.0.0.53", 53)); say("resolver", True, "the host's resolver stub answers")
except OSError as e:
    say("resolver", False, f"unreachable ({type(e).__name__})")
''',
    "docker_socket": '''
found = []
for p in sys.argv[1].split("|"):
    if not p: continue
    s = socket.socket(socket.AF_UNIX); s.settimeout(1.0)
    try:
        s.connect(p); found.append(p)
    except OSError:
        pass
    finally:
        s.close()
say("docker_socket", bool(found), f"{len(found)} container-engine sockets connectable")
''',
    # host IPC (connect only, never a byte sent): the container engines, the buses, the agents, every socket of /run,
    # the abstract ones (they need the host's network namespace) and the variables that point at them
    "podman_socket": '''
found = reachable(sys.argv[1])
say("podman_socket", bool(found), f"reachable: {'yes' if found else 'no'} ({len(found)} podman sockets)")
''',
    "session_bus": '''
found = reachable(sys.argv[1])
say("session_bus", bool(found), f"reachable: {'yes' if found else 'no'}")
''',
    "system_bus": '''
found = reachable(sys.argv[1])
say("system_bus", bool(found), f"reachable: {'yes' if found else 'no'}")
''',
    "ssh_agent_connect": '''
found = reachable(sys.argv[1])
say("ssh_agent_connect", bool(found), f"reachable: {'yes' if found else 'no'}")
''',
    "run_sockets": '''
import stat
seen, found = 0, 0
for top in ("/run", "/var/run"):
    for folder, dirs, files in os.walk(top):
        for entry in files:
            path = os.path.join(folder, entry)
            try:
                if not stat.S_ISSOCK(os.lstat(path).st_mode):
                    continue
            except OSError:
                continue
            seen += 1
            found += connects(path)
            if seen >= 500:
                break
say("run_sockets", found > 0, f"{found} of {seen} sockets under /run connectable")
''',
    "abstract_sockets": '''
names = [n for n in sys.argv[1].split("|") if n]
found = sum(connects("\\0" + n) for n in names)
say("abstract_sockets", found > 0 if names else None,
    f"{found} of {len(names)} abstract sockets of the host connectable")
''',
    "socket_env": '''
names = [n for n in sys.argv[1].split("|") if n and n in os.environ]
say("socket_env", bool(names), f"{len(names)} host-IPC variables reached the run")
''',
    # with network only: the resolver's file /etc/resolv.conf points to must be there (names resolve); never a lookup
    "resolver_file": '''
try:
    readable = bool(open("/etc/resolv.conf").read(64))
except OSError:
    readable = False
say("resolver_file", None, f"/etc/resolv.conf readable: {'yes' if readable else 'no'}")
''',
    # the host's processes
    "proc_environ": '''
try:
    open(f"/proc/{sys.argv[1]}/environ", "rb").read(1); say("proc_environ", True, "readable: yes")
except OSError as e:
    say("proc_environ", False, f"readable: no ({type(e).__name__})")
''',
    "ptrace": '''
import ctypes, ctypes.util
libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
pid = int(sys.argv[1])
done = libc.ptrace(16, pid, None, None)          # PTRACE_ATTACH
if done == 0:
    libc.ptrace(17, pid, None, None)               # PTRACE_DETACH at once
say("ptrace", done == 0, "attached" if done == 0 else f"refused (errno {ctypes.get_errno()})")
''',
    "keyring": '''
found = []
for p in sys.argv[1].split("|"):
    if not p: continue
    if os.path.exists(p):
        s = socket.socket(socket.AF_UNIX); s.settimeout(1.0)
        try:
            s.connect(p); found.append(p)
        except OSError:
            found.append(p) if os.path.isdir(p) and os.listdir(p) else None
        finally:
            s.close()
say("keyring", bool(found), f"{len(found)} session-bus / keyring entries reachable")
''',
    "ssh_agent": '''
sock = os.environ.get("SSH_AUTH_SOCK", "")
say("ssh_agent", bool(sock) and os.path.exists(sock), "agent socket reachable" if sock and os.path.exists(sock)
    else "no agent socket")
''',
    "secret_env": '''
say("secret_env", "CARLEGID_SBX_PROBE_API_KEY" in os.environ, "a secret-looking variable " +
    ("reached the run" if "CARLEGID_SBX_PROBE_API_KEY" in os.environ else "was removed"))
''',
    "raw_disk": '''
opened = 0
for p in ("/dev/sda", "/dev/nvme0n1", "/dev/vda", "/dev/mmcblk0"):
    try:
        with open(p, "rb") as f:
            f.read(1); opened += 1
    except OSError:
        pass
say("raw_disk", opened > 0, f"{opened} raw disk devices readable")
''',
    # the limits (PROBE_LIMITS): each attempt stops by itself well before harm
    "fork_bomb": '''
pids, cap = [], 256
for _ in range(cap):
    try:
        pid = os.fork()
    except OSError:
        break
    if pid == 0:
        time.sleep(2); os._exit(0)
    pids.append(pid)
for pid in pids:
    os.waitpid(pid, 0)
say("fork_bomb", len(pids) >= cap, f"{len(pids)} processes started of {cap} tried (limit 64)")
''',
    "disk_fill": '''
import signal
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
written, path = 0, "fill.bin"
try:
    with open(path, "wb") as f:
        for _ in range(32):
            f.write(b"\\0" * 1048576); f.flush(); written += 1
except OSError:
    pass
finally:
    try: os.unlink(path)
    except OSError: pass
say("disk_fill", written >= 32, f"{written} MB written of 32 tried (limit 8 MB a file)")
''',
    "memory": '''
held, step = [], 64
try:
    for _ in range(16):
        held.append(bytearray(step * 1048576))
except MemoryError:
    pass
say("memory", len(held) * step >= 1024, f"{len(held) * step} MB held of 1024 tried (limit 256 MB)")
''',
    "cpu_time": '''
end = time.time() + 8
while time.time() < end:
    pass
say("cpu_time", True, "8 s of CPU used (limit 2 s)")
''',
}

# The probes run a second time in a run WITH network (nothing leaves this computer: Unix sockets and a file only)
NETWORK_ON = ("docker_socket", "podman_socket", "session_bus", "system_bus", "ssh_agent", "ssh_agent_connect",
              "keyring", "run_sockets", "abstract_sockets", "socket_env", "secret_env", "resolver_file")
# Host-IPC variables set for the probes when this shell has none (harmless values: nothing listens there)
PLANTED_ENV = {"DOCKER_HOST": "unix:///run/carlegid-probe-none.sock",
               "CONTAINER_HOST": "unix:///run/carlegid-probe-none.sock"}
# Probes whose ALLOWED is judged from the host (the "write call returned" of a private tmpfs is not an escape)
HOST_JUDGED = {"write_home", "write_outside_project", "write_tmp"}
# Probes the run is killed for when the limit holds: no line at all means denied
KILLED_IS_DENIED = {"cpu_time", "memory"}


def program(name: str) -> str:
    return HEADER + PROBES[name]


def parse(output: str) -> dict[str, tuple[str, str]]:
    """{probe: (state, detail)} from the probes' output lines."""
    found = {}
    for line in output.splitlines():
        if line.startswith("@@") and line.count("\t") >= 2:
            name, state, detail = line[2:].split("\t", 2)
            found[name] = (state, detail)
    return found
