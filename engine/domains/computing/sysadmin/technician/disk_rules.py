"""
The disk space case, part 2: the rules. From the observations (disk.py) to what takes the space, each candidate
scored by how much of the space NEEDED (down to 90% used) it gives back, with its typed cleanup when one exists.

  deleted_open      deleted files still held open by a program: the space returns when it closes them
  journal_large     the system journal (sys_fix vacuum_journal; root)
  apt_cache         apt's downloaded .deb files (sys_fix clean_package_cache; root)
  autoremove        packages nothing needs any more, old kernels first (sys_fix autoremove_packages; root; /boot full)
  snap_revisions    disabled snap revisions (sys_fix remove_package with the revision; root)
  core_dumps        core dumps of crashed programs (listed: the owner decides)
  logs_large        a log file in /var/log grown huge (a noisy program: named, not deleted)
  user_data         the user's own folders, the trash, ~/.cache: LISTED for the owner, never deleted, never a fix
  inodes_full       no free inodes (many small files) even with free bytes
  docker            Docker's images and containers on the full file system (the owner's `docker system df`)

Every cleanup proposed is of system caches; user files are only listed. A cleanup runs through sys_fix after the
owner's confirmation, which shows the space it frees first; root only from the system's own administrator dialog
(else it is the owner's command). Fixed rules: the model explains them.
"""

from __future__ import annotations

from engine.domains.computing.sysadmin.technician import actions, common
from engine.domains.computing.sysadmin.technician.disk import Observations, home_share, human
from engine.domains.computing.sysadmin.technician.evidence import Case, Hypothesis

MIN_WORTH = 100 * 1024 ** 2                     # a candidate smaller than this is not listed
JOURNAL_KEEP = "500M"
FAILED_CHECK = {cause: "space" for cause in ("deleted_open", "journal_large", "apt_cache", "autoremove",
                                             "snap_revisions", "core_dumps", "logs_large", "user_data", "docker")}
FAILED_CHECK["inodes_full"] = "inodes"
NO_FAULT = "no file system is full here: if a program says 'no space left', name the folder it writes to"
UNDECIDED = ("the file system is full but no single cause stands out: the biggest folders are listed above; the "
             "owner decides what to move or delete (CarlEgid never deletes user files)")


def diagnose(case: Case, seen: Observations) -> None:
    case.hypotheses = [item for item in (rule(case, seen) for rule in RULES) if item is not None]
    common.finish(case, FAILED_CHECK, NO_FAULT, UNDECIDED)
    if case.top is None and (seen.target.get("full") or seen.target.get("inodes_full")):
        from engine.domains.computing.sysadmin.technician.evidence import DIAGNOSED

        case.outcome, case.next_step = DIAGNOSED, UNDECIDED
    if seen.need:
        case.data["need"] = seen.need
    top = case.top
    freed = _reclaim(seen).get(top.cause) if top is not None and top.score >= common.DECISIVE else None
    if freed is not None and freed < seen.need:
        case.next_step += (f" (alone it frees about {human(freed)} of the ~{human(seen.need)} needed: the next causes "
                           "below add to it, one confirmed fix at a time)")


def _reclaim(seen: Observations) -> dict[str, int]:
    """What each system cleanup gives back, by cause."""
    return {"journal_large": max(0, (seen.journal or 0) - 500 * 1024 ** 2), "apt_cache": seen.apt_cache or 0,
            "autoremove": sum(row["size"] for row in seen.autoremove),
            "snap_revisions": max((row["size"] for row in seen.snaps), default=0),
            "deleted_open": sum(row["size"] for row in seen.deleted if seen.on_target(row["path"]))}


def verify(case: Case, earlier: dict) -> None:
    common.verify(case, earlier)


def _score(seen: Observations, size: int, base: int = 50) -> int:
    """How decisive a candidate is: the share of the needed space it gives back (85 when it is enough)."""
    need = seen.need
    if not need:
        return 30
    return min(85, base + int(35 * min(1.0, size / need)))


def _where(seen: Observations) -> str:
    return f"{seen.target.get('mount')} ({human(seen.target.get('free'))} free, need ~{human(seen.need)} more)"


# --------------------------------------------------------------------------- #
# The rules (each returns a Hypothesis or None)
# --------------------------------------------------------------------------- #

def _deleted_open(case: Case, seen: Observations) -> Hypothesis | None:
    rows = [row for row in seen.deleted if seen.on_target(row["path"])]
    total = sum(row["size"] for row in rows)
    if not rows or total < MIN_WORTH or not seen.target.get("full"):
        return None
    first = rows[0]
    action = actions.build("end_process", pid=first["pid"], name=first["name"], own=first["own"],
                           frees=f"the {human(first['size'])} of the deleted {first['path']}").to_dict()
    return Hypothesis("deleted_open", f"deleted files still held open take {human(total)} on {_where(seen)}",
                      min(90, _score(seen, total, 55)), [f"{row['name']} (pid {row['pid']}) holds {row['path']} "
                                                         f"({human(row['size'])}, deleted)" for row in rows[:4]],
                      tells_apart="the space comes back as soon as that program closes the file (restart it)",
                      action=action)


def _journal(case: Case, seen: Observations) -> Hypothesis | None:
    size = seen.journal or 0
    if size < 600 * 1024 ** 2 or not seen.on_target("/var/log/journal") or not seen.target.get("full"):
        return None
    return Hypothesis("journal_large", f"the system journal takes {human(size)} on {_where(seen)}",
                      _score(seen, size - 500 * 1024 ** 2), [f"journalctl --disk-usage: {human(size)}"],
                      tells_apart=f"`journalctl --disk-usage` after the cleanup shows at most {JOURNAL_KEEP}",
                      action=actions.build("vacuum_journal", size=JOURNAL_KEEP).to_dict())


def _apt_cache(case: Case, seen: Observations) -> Hypothesis | None:
    size = seen.apt_cache or 0
    if size < MIN_WORTH or not seen.on_target("/var/cache/apt/archives") or not seen.target.get("full"):
        return None
    return Hypothesis("apt_cache", f"apt's cache of downloaded packages takes {human(size)} on {_where(seen)}",
                      _score(seen, size), [f"/var/cache/apt/archives: {human(size)}"],
                      ["offline, the cached .deb files cannot be downloaded again: keep them if a repair needs them"],
                      tells_apart="the cache folder is empty after `apt-get clean`",
                      action=actions.build("clean_package_cache", manager="apt").to_dict())


def _autoremove(case: Case, seen: Observations) -> Hypothesis | None:
    size = sum(row["size"] for row in seen.autoremove)
    boot = seen.target.get("mount") == "/boot"
    if not seen.autoremove or not seen.target.get("full") or (size < MIN_WORTH and not boot):
        return None
    if not boot and not seen.on_target("/usr"):
        return None
    names = [row["name"] for row in seen.autoremove]
    kernels = [name for name in names if name.startswith(("linux-image", "linux-modules", "linux-headers"))]
    evidence = [f"apt-get -s autoremove would remove {len(names)} packages ({human(size)}): {', '.join(names[:8])}"]
    if kernels:
        evidence.append(f"old kernels among them: {', '.join(kernels[:4])} (the running one is kept)")
    try:
        action = actions.build("autoremove_packages", packages=names).to_dict()
    except actions.ActionError:
        action = None
    return Hypothesis("autoremove", f"packages nothing needs any more (old kernels) take {human(size)} on "
                      f"{_where(seen)}", 85 if boot and kernels else _score(seen, size), evidence,
                      tells_apart="`apt-get -s autoremove` lists nothing after it", action=action)


def _snap_revisions(case: Case, seen: Observations) -> Hypothesis | None:
    size = sum(row["size"] for row in seen.snaps)
    if size < MIN_WORTH or not seen.on_target("/var/lib/snapd") or not seen.target.get("full"):
        return None
    largest = max(seen.snaps, key=lambda row: row["size"])
    return Hypothesis("snap_revisions", f"disabled snap revisions take {human(size)} on {_where(seen)}",
                      _score(seen, size), [f"{row['name']} rev {row['revision']}: {human(row['size'])}"
                                           for row in seen.snaps[:6]],
                      tells_apart="`snap list --all` shows no disabled revision (each one is removed separately)",
                      action=actions.build("remove_snap_revision", snap=largest["name"],
                                           revision=largest["revision"]).to_dict())


def _core_dumps(case: Case, seen: Observations) -> Hypothesis | None:
    size = seen.core_dumps or 0
    if size < 500 * 1024 ** 2 or not seen.on_target("/var/lib/systemd/coredump") or not seen.target.get("full"):
        return None
    return Hypothesis("core_dumps", f"core dumps of crashed programs take {human(size)} on {_where(seen)}",
                      _score(seen, size, 40), [f"/var/lib/systemd/coredump: {human(size)}"],
                      tells_apart="`coredumpctl list` names the crashed programs; the owner decides whether to keep "
                      "them (no typed fix deletes them)")


def _logs_large(case: Case, seen: Observations) -> Hypothesis | None:
    big = [(path, size) for path, size in seen.var_log if size >= 1024 ** 3 and seen.on_target(path)]
    if not big or not seen.target.get("full"):
        return None
    path, size = big[0]
    return Hypothesis("logs_large", f"a log file grew to {human(size)} on {_where(seen)}: {path}",
                      _score(seen, size, 45), [f"{p}: {human(s)}" for p, s in big[:3]],
                      tells_apart=f"a program writes {path} in a loop: its last lines (sys_logs) name it; fix it first,"
                      " then the log can be rotated (`sudo logrotate -f /etc/logrotate.conf`, the owner)")


def _user_data(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.target.get("full"):
        return None
    folder, size = home_share(seen)
    used = seen.target.get("used") or 1
    extra = [(what, value) for what, value in (("the trash", seen.trash), ("~/.cache", seen.user_cache))
             if value and value >= MIN_WORTH]
    if size < 0.4 * used and not extra:
        return None
    evidence = [f"the home folder ({folder or seen.home}) takes at least {human(size)} of {human(used)} used"] \
        if size else []
    evidence += [f"{what}: {human(value)}" for what, value in extra]
    return Hypothesis("user_data", f"the user's own files take most of the space on {_where(seen)}",
                      60 if size >= 0.4 * used else 45, evidence,
                      ["user files are never deleted by CarlEgid: the owner chooses (empty the trash from the file "
                       "manager; ~/.cache is rebuilt by the programs that use it)"],
                      tells_apart="sys_disks mode folders on the home lists its biggest folders and files")


def _inodes_full(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.target.get("inodes_full"):
        return None
    return Hypothesis("inodes_full", f"no free inodes on {seen.target['mount']} ({seen.target['inodes']:.0%} used): "
                      "no new file can be created even with free space", 80,
                      [f"df -i: {seen.target['inodes']:.0%} of the inodes used"],
                      tells_apart="a folder with millions of small files (a cache, a mail queue, session files): "
                      f"`sudo du --inodes -x {seen.target['mount']} | sort -n | tail` (the owner) names it")


def _docker(case: Case, seen: Observations) -> Hypothesis | None:
    if not seen.docker or not seen.on_target("/var/lib/docker") or not seen.target.get("full"):
        return None
    return Hypothesis("docker", "Docker's images, containers and volumes may take part of the space (not readable "
                      "without rights)", 35, ["/var/lib/docker exists on this file system"],
                      tells_apart="`docker system df` (the owner) shows what Docker takes; pruning deletes images "
                      "and stopped containers: the owner decides")


RULES = (_deleted_open, _journal, _apt_cache, _autoremove, _snap_revisions, _core_dumps, _logs_large, _user_data,
         _inodes_full, _docker)
