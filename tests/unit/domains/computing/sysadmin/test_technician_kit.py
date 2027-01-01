"""
The technician's offline kit (DI26), all recorded: commands.run replaced (dpkg-query, apt-cache, apt-get
--print-uris, dpkg-deb, gpgv), stand-in .deb files, nothing downloaded or installed.

  - plan: installed packages reused (size, licence), missing ones listed with their transitive dependencies, the
    SHA256 of the target's signed index (apt prints MD5 only), the size before fetching, the commands for a connected
    machine, a name the exact release lacks reported, the other families' commands marked not yet proven;
  - verify: a complete kit passes; a missing dependency, an altered file, other control fields, a hash that is not in
    the signed index, another release / architecture are refused before anything is installed;
  - import: atomic, the last valid kit kept when a new one fails; the install is the owner's command (root, apt
    --no-download from the kit), never run.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.domains.computing.sysadmin import commands
from engine.domains.computing.sysadmin.technician import kit, kit_verify
from tests.support.samples import technician_samples as T
from tests.unit.domains.computing.sysadmin.test_sysadmin_engine import FakeRunner

HOST = {"distro": "ubuntu", "like": ["debian"], "release": "24.04", "codename": "noble", "arch": "amd64",
        "kernel": "6.8.0-45-generic"}


class KitRunner(FakeRunner):
    """dpkg-deb -f answers from the file's name (its real control fields are what a tampered file changes)."""

    def __init__(self, table, fields=None):
        super().__init__(table)
        self.fields = fields or {}

    def run(self, argv, timeout=20.0, input=None, shown=""):
        if argv and argv[0] == "dpkg-deb":
            self.calls.append(" ".join(map(str, argv)))
            name = Path(argv[2]).name
            out = self.fields.get(name, T.dpkg_deb_fields(name))
            return commands.CommandResult([str(a) for a in argv], 0, out, "")
        return super().run(argv, timeout, input, shown)


@pytest.fixture()
def runner(monkeypatch):
    fake = KitRunner([("dpkg-query", T.DPKG_QUERY, 0), ("apt-cache policy", T.APT_POLICY, 0),
                      ("--print-uris", T.print_uris(), 0), ("apt-cache show", T.apt_show(), 0)])
    monkeypatch.setattr(commands, "run", fake.run)
    monkeypatch.setattr(commands, "which", fake.which)
    return fake


def _fetched(tmp_path, manifest, skip=(), tamper=()):
    folder = tmp_path / "fetched"
    (folder / "debs").mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for name in (T.LIB_DEB, T.V4L_DEB):
        if name not in skip:
            data = T.deb_bytes(name)
            (folder / "debs" / name).write_bytes(data[:-1] + b"X" if name in tamper else data)
    return folder


def test_plan_reuses_installed_and_lists_the_transaction(runner, tmp_path):
    root = tmp_path / "root"
    T.write(root, "usr/share/doc/kmod/copyright", "Format: dep5\nLicense: GPL-2+\n\nFiles: libkmod/*\nLicense: "
                                                  "LGPL-2.1+\n")
    manifest = kit.plan(["diagnosis"], HOST, root=root)
    rows = {row["name"]: row for row in manifest["packages"]}
    assert {name for name, row in rows.items() if row["state"] == "installed"} == {"pciutils", "usbutils", "kmod"}
    assert rows["kmod"]["licence"] == "GPL-2+, LGPL-2.1+"
    assert rows["v4l-utils"]["state"] == "to_fetch" and rows["v4l-utils"]["wanted_by"] == ["diagnosis"]
    assert rows["libv4l-0t64"]["wanted_by"] == ["dependency"]              # a transitive dependency
    assert rows["v4l-utils"]["sha256"] == T.sha256(T.deb_bytes(T.V4L_DEB))  # from the signed index, not MD5
    assert manifest["size_to_fetch"] == len(T.deb_bytes(T.V4L_DEB)) + len(T.deb_bytes(T.LIB_DEB))
    assert manifest["sources"] == ["http://archive.ubuntu.com/ubuntu"] and manifest["problems"] == []
    assert any(line.startswith("apt-get download ") and "v4l-utils=1.26.1-4build3" in line
               for line in manifest["fetch_commands"])
    assert manifest["kit_id"].startswith("ubuntu-24.04-amd64-diagnosis-") and manifest["format"] == kit.FORMAT
    for call in runner.calls:                                   # nothing fetched, nothing installed
        words = call.split()
        assert "download" not in words and not (words[0] == "apt-get" and "--print-uris" not in words)


def test_plan_reports_a_name_the_release_lacks_and_other_families(runner):
    runner.table = [("dpkg-query", T.DPKG_QUERY, 0), ("apt-cache policy", T.APT_POLICY_MISSING, 0)]
    manifest = kit.plan(["diagnosis"], HOST)
    assert any("v4l-utils: not in this release's local apt index" in p for p in manifest["problems"])
    fedora = kit.plan(["diagnosis"], {"distro": "fedora", "release": "41", "arch": "x86_64"})
    assert "not yet proven" in fedora["coverage"] and fedora["fetch_commands"][0].startswith("dnf download --resolve")
    with pytest.raises(ValueError):
        kit.wanted(["everything"], "debian")


def test_verify_accepts_a_complete_kit_and_refuses_the_rest(runner, tmp_path):
    manifest = kit.plan(["diagnosis"], HOST)
    good = kit_verify.verify(_fetched(tmp_path / "a", manifest), HOST, root=tmp_path)
    assert good["ok"] and len([line for line in good["checked"] if line.endswith("OK")]) == 2
    missing = kit_verify.verify(_fetched(tmp_path / "b", manifest, skip=(T.LIB_DEB,)), HOST, root=tmp_path)
    assert not missing["ok"] and any(r.startswith("incomplete: libv4l-0t64") for r in missing["refused"])
    altered = kit_verify.verify(_fetched(tmp_path / "c", manifest, tamper=(T.V4L_DEB,)), HOST, root=tmp_path)
    assert any("altered: v4l-utils" in r and "SHA256" in r for r in altered["refused"])
    runner.fields = {T.V4L_DEB: "Package: v4l-utils\nVersion: 9.9\nArchitecture: amd64\n"}
    other = kit_verify.verify(_fetched(tmp_path / "d", manifest), HOST, root=tmp_path)
    assert any("altered: v4l-utils" in r and "9.9" in r for r in other["refused"])
    runner.fields = {}
    runner.table = [("apt-cache show", T.apt_show(tamper=T.V4L_DEB), 0)]
    unsigned = kit_verify.verify(_fetched(tmp_path / "e", manifest), HOST, root=tmp_path)
    assert any("unverifiable: v4l-utils" in r and "signed apt index" in r for r in unsigned["refused"])
    for key, value in (("release", "22.04"), ("arch", "arm64")):
        wrong = kit_verify.verify(_fetched(tmp_path / f"f{key}", manifest), {**HOST, key: value}, root=tmp_path)
        assert not wrong["ok"] and wrong["refused"][0].startswith(f"incompatible: the kit is for {key}")


def test_import_is_atomic_and_keeps_the_last_valid_kit(runner, tmp_path):
    manifest = kit.plan(["diagnosis"], HOST)
    kits = tmp_path / "kits"
    done = kit_verify.import_kit(_fetched(tmp_path / "a", manifest), kits, HOST, root=tmp_path)
    assert done["imported"] and kit_verify.current_kit(kits) == kits / manifest["kit_id"]
    assert (kits / manifest["kit_id"] / "debs" / "partial").is_dir() and oct(kits.stat().st_mode)[-3:] == "700"
    broken = kit_verify.import_kit(_fetched(tmp_path / "b", manifest, tamper=(T.LIB_DEB,)), kits, HOST, root=tmp_path)
    assert not broken["imported"] and kit_verify.current_kit(kits) == kits / manifest["kit_id"]
    assert T.sha256((kits / manifest["kit_id"] / "debs" / T.LIB_DEB).read_bytes()) == T.sha256(T.deb_bytes(T.LIB_DEB))
    assert not [p for p in kits.iterdir() if p.name.startswith(".incoming")]
    action = kit_verify.install_action(kit_verify.current_kit(kits))
    assert action["needs_root"] and action["via"] == "" and action["command"].startswith("sudo apt-get install "
                                                                                          "--no-download -o ")
    assert "v4l-utils=1.26.1-4build3" in action["command"] and "libv4l" not in action["command"]
    assert action["undo"] == "sudo apt-get remove v4l-utils"
    assert not any(call.startswith(("apt-get install", "sudo", "pkexec")) for call in runner.calls)
