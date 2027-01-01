"""
SR26-09: is data/ on an encrypted volume (engine/maintenance/disk_encryption.py)? A fake mount table and a fake
/sys/block tree: LUKS directly under the file system, LVM on LUKS, a plain partition, a network or memory file
system, a device sysfs cannot describe; the mount holding the folder is the longest mount point above it (escaped
spaces too); the FileVault and BitLocker readings. Nothing is encrypted or mounted.
"""

from __future__ import annotations

from pathlib import Path

from engine.maintenance import disk_encryption as disk

MOUNTINFO = """22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw
30 22 253:0 / /home rw,relatime shared:2 - ext4 /dev/mapper/vg-home rw
31 22 253:1 / /srv/plain rw,relatime shared:3 - xfs /dev/sdb1 rw
32 22 0:40 / /mnt/share rw,relatime shared:4 - nfs4 server:/export rw
33 22 0:41 / /tmp rw,nosuid shared:5 - tmpfs tmpfs rw
34 30 253:2 / /home/u/My\\040Data rw,relatime shared:6 - ext4 /dev/mapper/luks-data rw
"""


def _block(root: Path, name: str, uuid: str = "", slaves: tuple[str, ...] = ()) -> None:
    folder = root / "class" / "block" / name
    (folder / "slaves").mkdir(parents=True, exist_ok=True)
    if uuid:
        (folder / "dm").mkdir(exist_ok=True)
        (folder / "dm" / "uuid").write_text(uuid + "\n")
    for slave in slaves:
        (folder / "slaves" / slave).mkdir(exist_ok=True)


def _sys(tmp_path: Path, devices: dict[str, str]) -> Path:
    """A fake /sys and /dev: devices {"/dev/mapper/x": "dm-0"} are symbolic links to their block names."""
    root = tmp_path / "sys"
    for device, name in devices.items():
        link = tmp_path / device.lstrip("/")
        link.parent.mkdir(parents=True, exist_ok=True)
        target = tmp_path / "dev" / name
        target.touch()
        if link != target:
            link.symlink_to(target)
    return root


def _state(tmp_path, folder, sys_root, table=MOUNTINFO):
    text = table.replace("/dev/", f"{tmp_path}/dev/")
    return disk.linux_state(Path(folder), text, True, sys_root, use_lsblk=False)


def test_luks_under_lvm_and_directly_under_the_file_system_are_encrypted(tmp_path):
    root = _sys(tmp_path, {"/dev/mapper/vg-home": "dm-1", "/dev/mapper/luks-data": "dm-3"})
    _block(root, "dm-1", "LVM-abc", ("dm-0",))
    _block(root, "dm-0", "CRYPT-LUKS2-1234-luks", ("nvme0n1p3",))
    _block(root, "nvme0n1p3")
    _block(root, "dm-3", "CRYPT-LUKS1-9999")
    home = _state(tmp_path, "/home/u/projects", root)
    assert home["state"] == disk.ENCRYPTED and home["method"] == "dm-crypt"
    assert _state(tmp_path, "/home/u/My Data/data", root)["state"] == disk.ENCRYPTED     # \\040 = a space


def test_a_plain_partition_or_plain_lvm_is_not_encrypted(tmp_path):
    root = _sys(tmp_path, {"/dev/sdb1": "sdb1", "/dev/mapper/vg-home": "dm-1"})
    _block(root, "sdb1")
    _block(root, "dm-1", "LVM-abc", ("sda2",))
    _block(root, "sda2")
    assert _state(tmp_path, "/srv/plain/data", root)["state"] == disk.NOT_ENCRYPTED
    found = _state(tmp_path, "/home/u/data", root)
    assert found["state"] == disk.NOT_ENCRYPTED and found["device"].endswith("vg-home")


def test_network_memory_and_unreadable_devices_are_unknown(tmp_path):
    root = _sys(tmp_path, {})
    assert _state(tmp_path, "/mnt/share/data", root)["reason"] == "filesystem:nfs4"
    assert _state(tmp_path, "/tmp/x", root)["reason"] == "memory_filesystem"
    unread = _state(tmp_path, "/data", root)                    # / on nvme0n1p2, absent from the fake sysfs
    assert unread["state"] == disk.UNKNOWN and unread["reason"] == "device_unreadable"
    assert disk.linux_state(Path("/x"), "", True, root, use_lsblk=False)["reason"] == "no_mount_table"


def test_the_proc_mounts_format_and_the_longest_mount_point():
    table = "/dev/sda1 / ext4 rw 0 0\n/dev/sdb1 /home ext4 rw 0 0\n/dev/sdc1 /home2 ext4 rw 0 0\nhome /home/u ecryptfs rw 0 0\n"
    mounts = disk.parse_mounts(table, mountinfo=False)
    assert disk.mount_of(Path("/home2/x"), mounts)[2] == "/dev/sdc1"         # never /home for /home2
    assert disk.mount_of(Path("/home/other"), mounts)[2] == "/dev/sdb1"
    assert disk.linux_state(Path("/home/u/data"), table, False, Path("/nonexistent"), use_lsblk=False)["method"] == \
        "ecryptfs"


def test_filevault_and_bitlocker_where_readable():
    assert disk.macos_state("FileVault is On.\n")["state"] == disk.ENCRYPTED
    assert disk.macos_state("FileVault is Off.\n")["state"] == disk.NOT_ENCRYPTED
    assert disk.macos_state(None)["state"] == disk.UNKNOWN
    assert disk.windows_state("Conversion Status: Fully Encrypted\nProtection Status: Protection On")["method"] == \
        "BitLocker"
    assert disk.windows_state("Conversion Status: Fully Decrypted\nProtection Status: Protection Off")["state"] == \
        disk.NOT_ENCRYPTED
    assert disk.windows_state(None)["reason"] == "bitlocker_unreadable"         # manage-bde needs an administrator
