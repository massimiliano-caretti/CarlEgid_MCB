"""
The packaged installs: scripts/release/package_manifests.py (the Homebrew formula and the winget manifests filled
from a release archive), the packaged `carlegid` launchers and the Docker setup (scripts/install/docker). Offline:
fake archives, no image built or pulled; `docker compose config` only when the compose plugin is installed.
"""

from __future__ import annotations

import http.server
import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "release" / "package_manifests.py"
DOCKER = PROJECT / "scripts" / "install" / "docker"
PACKAGED = PROJECT / "scripts" / "launch" / "packaged_carlegid.sh"
NEW_FILES = [*(path for folder in (PROJECT / "scripts" / "install" / "homebrew", PROJECT / "scripts" / "install" / "winget",
                                   DOCKER) for path in sorted(folder.iterdir()) if path.is_file()),
             PACKAGED, PROJECT / "scripts" / "launch" / "windows" / "carlegid_packaged.cmd", PROJECT / "docs" / "INSTALL.md"]


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def manifests():
    return _module(SCRIPT, "script_package_manifests")


def _live_version() -> str:
    """The repository's own version as a package version (G:001.0545 -> 1.545): the archives of a release carry it."""
    number = (PROJECT / "config" / "VERSION").read_text(encoding="utf-8").strip().split(":")[-1].split(".")
    return f"{int(number[0])}.{int(number[1])}"


def _archives(tmp_path: Path) -> tuple[Path, Path]:
    version = _live_version()
    tarball, archive = tmp_path / f"carlegid-{version}.tar.gz", tmp_path / f"carlegid-{version}.zip"
    tarball.write_bytes(b"tar" * 100)
    archive.write_bytes(b"zip" * 100)
    return tarball, archive


# --------------------------------------------------------------------------- #
# The release script
# --------------------------------------------------------------------------- #

def test_package_version_of_the_version_file(manifests):
    assert manifests.package_version("G:001.0518\n") == "1.518"
    with pytest.raises(ValueError):
        manifests.package_version("1.0")


def test_fill_refuses_a_placeholder_without_value(manifests):
    assert manifests.fill("a @X@ b", {"X": "1"}) == "a 1 b"
    with pytest.raises(KeyError):
        manifests.fill("@X@ @Y@", {"X": "1"})


def test_main_writes_a_checked_formula_and_winget_manifests(manifests, tmp_path):
    tarball, archive = _archives(tmp_path)
    out = tmp_path / "packaging"
    assert manifests.main(["--repo-url", "https://example.org/carlegid", "--tarball", str(tarball), "--zip",
                           str(archive), "--out", str(out), "--license", "MIT"]) == 0
    formula = (out / "homebrew" / "carlegid.rb").read_text(encoding="utf-8")
    assert manifests.check_formula(formula) == []
    assert f'sha256 "{manifests.sha256_of(tarball)}"' in formula and 'license "MIT"' in formula
    version = manifests.package_version((PROJECT / "config" / "VERSION").read_text(encoding="utf-8"))   # the live one
    assert f'url "https://example.org/carlegid/releases/download/v{version}/carlegid-{version}.tar.gz"' in formula
    folder = out / "winget" / "manifests" / "c" / "CarlEgid" / "CarlEgid" / version
    kinds = {"version": "CarlEgid.CarlEgid.yaml", "installer": "CarlEgid.CarlEgid.installer.yaml",
             "defaultLocale": "CarlEgid.CarlEgid.locale.en-US.yaml"}
    for kind, name in kinds.items():
        manifest = yaml.safe_load((folder / name).read_text(encoding="utf-8"))
        assert manifests.check_winget(kind, manifest, "CarlEgid.CarlEgid", version) == []
    installer = yaml.safe_load((folder / kinds["installer"]).read_text(encoding="utf-8"))
    assert installer["Installers"][0]["InstallerSha256"] == manifests.sha256_of(archive)
    nested = installer["NestedInstallerFiles"][0]["RelativeFilePath"]
    assert nested == f"carlegid-{version}\\scripts\\launch\\windows\\carlegid_packaged.cmd"
    assert (PROJECT / nested.split("\\", 1)[1].replace("\\", "/")).is_file()     # the launcher is in the tree
    assert (out / "SHA256SUMS").read_text().split()[::2] == [manifests.sha256_of(tarball), manifests.sha256_of(archive)]


def test_main_refuses_without_archives_or_with_a_plain_address(manifests, tmp_path):
    assert manifests.main(["--repo-url", "https://example.org/g", "--out", str(tmp_path)]) == 2
    tarball, archive = _archives(tmp_path)
    assert manifests.main(["--repo-url", "http://example.org/g", "--tarball", str(tarball), "--zip", str(archive),
                           "--out", str(tmp_path)]) == 2


def test_make_archives_with_git_archive(manifests, tmp_path):
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    (repo / "config" / "VERSION").write_text("G:001.0518\n")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org"}
    for command in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "release"]):
        subprocess.run(["git", "-C", str(repo), *command], check=True, env=env)
    tarball, archive = manifests.make_archives(repo, "HEAD", "1.518", tmp_path / "dist")
    import tarfile
    import zipfile
    assert "carlegid-1.518/config/VERSION" in tarfile.open(tarball).getnames()
    assert "carlegid-1.518/config/VERSION" in zipfile.ZipFile(archive).namelist()


def test_archives_carry_the_version_and_the_commit_they_were_made_from(manifests, tmp_path):
    """Launch report point 1: the version is the archived commit's (never the work tree's), RELEASE names the commit."""
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.org"}
    git = lambda *command: subprocess.run(["git", "-C", str(repo), *command], check=True, env=env,  # noqa: E731
                                          capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    for version in ("G:001.0518", "G:001.0519"):
        (repo / "config" / "VERSION").write_text(version + "\n")
        git("add", ".")
        git("commit", "-q", "-m", version)
    older = git("rev-parse", "HEAD~1")
    (repo / "config" / "VERSION").write_text("G:001.0999\n")                  # an uncommitted work-tree value
    out = tmp_path / "dist" / "packaging"
    assert manifests.main(["--repo-url", "https://example.org/carlegid", "--tree", str(repo), "--commit", "HEAD~1",
                           "--archives", "--out", str(out)]) == 0
    assert (tmp_path / "dist" / "carlegid-1.518.tar.gz").is_file()
    assert (out / "RELEASE").read_text() == f"version 1.518\ncommit {older}\n"
    sums = (out / "SHA256SUMS").read_text().split()
    assert sums[1::2] == ["carlegid-1.518.tar.gz", "carlegid-1.518.zip"]       # still `sha256sum -c` readable
    assert manifests.main(["--repo-url", "https://example.org/carlegid", "--tree", str(repo), "--commit", "nope",
                           "--archives", "--out", str(out)]) == 2


def test_check_formula_catches_broken_ones(manifests):
    good = ('class CarlEgid < Formula\n  url "https://e.org/a.tar.gz"\n  sha256 "' + "a" * 64 + '"\n'
            '  def install\n    x\n  end\n  test do\n    y\n  end\nend\n')
    assert manifests.check_formula(good) == []
    assert "a block without its 'end'" in manifests.check_formula(good.rsplit("end", 1)[0])
    assert "sha256 is not 64 hex digits" in manifests.check_formula(good.replace("a" * 64, "abc"))
    assert any(p.startswith("unfilled") for p in manifests.check_formula(good + "# @TARBALL_URL@\n"))


def test_check_winget_catches_a_missing_field_and_a_bad_hash(manifests):
    manifest = {"PackageIdentifier": "A.B", "PackageVersion": "1.0", "InstallerType": "zip", "ManifestType": "installer",
                "ManifestVersion": "1.12.0", "Installers": [{"InstallerUrl": "https://e.org/a.zip", "InstallerSha256": "x"}]}
    problems = manifests.check_winget("installer", manifest, "A.B", "1.0")
    assert "installer: InstallerSha256 is not 64 hex digits" in problems
    assert "installer: a zip needs NestedInstallerType and NestedInstallerFiles" in problems


# --------------------------------------------------------------------------- #
# The packaged launchers
# --------------------------------------------------------------------------- #

def test_launchers_parse():
    subprocess.run(["bash", "-n", str(PACKAGED)], check=True)
    subprocess.run(["sh", "-n", str(DOCKER / "entrypoint.sh")], check=True)
    for script in ("start_carlegid.sh", "stop_carlegid.sh"):
        subprocess.run(["bash", "-n", str(PROJECT / "scripts" / "launch" / script)], check=True)
    assert os.access(PACKAGED, os.X_OK) and os.access(DOCKER / "entrypoint.sh", os.X_OK)


def test_packaged_launcher_keeps_the_data_outside_the_install(tmp_path):
    fake_python = tmp_path / "python"
    fake_python.write_text('#!/bin/sh\necho "args=$*"\necho "home=$CARLEGID_HOME"\necho "local=$CARLEGID_LOCAL_CONFIG"\n'
                           'echo "pythonpath=$PYTHONPATH"\n')
    fake_python.chmod(fake_python.stat().st_mode | stat.S_IEXEC)
    state = tmp_path / "state with space"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "CARLEGID_HOME": str(PROJECT),
           "CARLEGID_PYTHON": str(fake_python), "CARLEGID_STATE": str(state)}
    output = subprocess.run([str(PACKAGED), "status"], env=env, capture_output=True, text=True, check=True).stdout
    assert "args=-m carlegid_cli status" in output and f"local={state}/settings.local.yaml" in output
    assert f"pythonpath={PROJECT}/integrations/cli" in output
    settings = yaml.safe_load((state / "settings.local.yaml").read_text())
    assert settings == {"paths": {"data_dir": f"{state}/data"}}
    (state / "settings.local.yaml").write_text("paths: {data_dir: /mine}\n")       # the owner's edit is never rewritten
    subprocess.run([str(PACKAGED), "status"], env=env, capture_output=True, check=True)
    assert (state / "settings.local.yaml").read_text() == "paths: {data_dir: /mine}\n"


def test_packaged_launcher_without_python_says_so(tmp_path):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "CARLEGID_HOME": str(PROJECT),
           "CARLEGID_PYTHON": str(tmp_path / "missing"), "CARLEGID_STATE": str(tmp_path / "s")}
    done = subprocess.run([str(PACKAGED)], env=env, capture_output=True, text=True)
    assert done.returncode == 1 and "Python was not found" in done.stderr and not (tmp_path / "s").exists()


def test_windows_launcher_asks_before_installing():
    text = (PROJECT / "scripts" / "launch" / "windows" / "carlegid_packaged.cmd").read_text(encoding="utf-8")
    assert 'set /p "ANSWER=Install them now? [y/N] "' in text and "--require-hashes" in text
    assert text.index("set /p") < text.index("pip install")


# --------------------------------------------------------------------------- #
# Docker
# --------------------------------------------------------------------------- #

def _compose(name: str) -> dict:
    return yaml.safe_load((DOCKER / name).read_text(encoding="utf-8"))


def test_compose_runs_engine_interface_and_ollama_with_volumes_outside_the_image():
    compose = _compose("compose.yaml")
    services = compose["services"]
    assert set(services) == {"engine", "interface", "ollama"}
    assert all(service["network_mode"] == "host" for service in services.values())
    engine = services["engine"]
    assert engine["build"]["dockerfile"] == "scripts/install/docker/Dockerfile"
    assert engine["healthcheck"]["test"][-1] == "engine"
    assert {"carlegid-state:/var/lib/carlegid", "carlegid-models:/models:ro"} <= set(engine["volumes"])
    assert services["interface"]["depends_on"]["engine"]["condition"] == "service_healthy"
    assert engine["depends_on"]["ollama"]["required"] is False            # an Ollama of the host serves as well
    assert set(compose["volumes"]) == {"carlegid-state", "carlegid-models", "carlegid-llamacpp", "ollama"}
    assert "ALL" in engine["cap_drop"] and "no-new-privileges:true" in engine["security_opt"]


def test_gpu_variants():
    nvidia = _compose("compose.nvidia.yaml")["services"]
    for service in ("engine", "ollama"):
        [device] = nvidia[service]["deploy"]["resources"]["reservations"]["devices"]
        assert device["driver"] == "nvidia" and device["capabilities"] == ["gpu"]
    rocm = _compose("compose.rocm.yaml")["services"]
    assert "/dev/kfd" in rocm["engine"]["devices"] and rocm["ollama"]["image"].endswith("-rocm}")
    assert rocm["engine"]["build"]["args"]["VULKAN"] == "1"
    intel = _compose("compose.intel.yaml")["services"]
    assert intel["engine"]["devices"] == ["/dev/dri"] and intel["ollama"]["environment"]["OLLAMA_VULKAN"] == "1"


def test_dockerfile_runs_unprivileged_with_the_version_healthcheck():
    text = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    users = [line.split()[1] for line in text.splitlines() if line.startswith("USER ")]
    assert users == ["carlegid"]
    assert "--require-hashes" in text and "healthcheck.py" in text and "ln -s /var/lib/carlegid/data data" in text
    assert "ollama pull" not in text and "huggingface" not in text.lower()
    assert "api/version" in (DOCKER / "healthcheck.py").read_text(encoding="utf-8")
    ignored = (DOCKER / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert {"data", "config/settings.local.yaml", "**/.git"} <= set(ignored)


def test_docker_settings_point_at_the_volumes():
    settings = yaml.safe_load((DOCKER / "settings.docker.yaml").read_text(encoding="utf-8"))
    assert settings["paths"] == {"data_dir": "/var/lib/carlegid/data", "models_dir": "/models"}
    assert settings["llamacpp"]["build_dirs"] == ["/opt/llama.cpp"]


def test_healthcheck_answers_only_when_the_service_does():
    health = _module(DOCKER / "healthcheck.py", "docker_healthcheck")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200 if self.path == "/api/version" else 404)
            self.end_headers()
            self.wfile.write(b'{"version": "G:001.0518"}')

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert health.answers(server.server_address[1], "/api/version")
    finally:
        server.shutdown()
        server.server_close()
    assert not health.answers(server.server_address[1], "/api/version")         # nothing listens there now


def test_docker_compose_config_when_available():
    docker = shutil.which("docker")
    if not docker or subprocess.run([docker, "compose", "version"], capture_output=True).returncode != 0:
        pytest.skip("the docker compose plugin is not installed")
    files = ["compose.yaml", "compose.nvidia.yaml"]
    command = [docker, "compose", *sum((["-f", str(DOCKER / f)] for f in files), []), "config", "--quiet"]
    subprocess.run(command, check=True, capture_output=True)


# --------------------------------------------------------------------------- #
# Public files
# --------------------------------------------------------------------------- #

def test_new_install_files_hold_no_private_text():
    sys.path.insert(0, str(PROJECT / "scripts" / "dev"))
    try:
        private = _module(PROJECT / "scripts" / "dev" / "sync_export.py", "script_sync_export").PRIVATE
    finally:
        sys.path.pop(0)
    for path in NEW_FILES:
        text = path.read_text(encoding="utf-8")
        assert not private.search(text), f"{path}: {private.search(text).group(0)}"
        assert "/home/" not in text and "PYTHON CODE" not in text, path
