"""
A CodiCEBook's own environment (engine/assistant/artifacts/runtime/kernel_env.py), with a fake agent environment and
a FAKE setup runner (nothing is downloaded or installed, no pip runs):
  - the notebook declares its packages in its own metadata; a URL, a path or an option is refused, never built;
  - the declared list is the setup key: the same list is the same key, a changed list a new one, built once;
  - HARD RULE: CarlEgid's own environment is never installed into: the build installs only into the cache's venv,
    with pip from that venv (--require-virtualenv, no user site), the agent's environment bound READ-ONLY in the
    build's sandbox, and a cache placed inside a protected environment is refused before anything runs;
  - the network of the build is the `registries` policy (the package registries only), for the build only;
  - the owner's approval is recorded once per key (who, when, what, what was missing); the old keys' caches go;
  - a declared, unbuilt environment refuses the kernel, saying what is missing; nothing declared or the switch off:
    the agent's environment, as before;
  - a cell's !pip install / %pip install never runs, the switch on or off: it names the packages to declare;
  - the kernel's sandbox reads the venv read-only with VIRTUAL_ENV set; the run record carries the environment's key
    and its packages, and "redo this" names a different environment;
  - Julia's and R's manifests are watched by dependency_watch.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime import kernel_env, provenance, provenance_view
from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.formats import ipynb
from engine.sandbox.core import detection
from engine.sandbox.core import limits as limits_module
from engine.sandbox.core.dependency_watch import MANIFESTS, dependency_snapshot
from engine.sandbox.environments import setup as env_setup
from engine.sandbox.network import proxy as net_proxy

ARTIFACT = "nb1"


def _agent_env(root: Path) -> Path:
    prefix = root / "agentenv"
    site = prefix / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for name, version in {"numpy": "1.26.4", "ipykernel": "7.0.0"}.items():
        (site / f"{name}-{version}.dist-info").mkdir(exist_ok=True)
    (prefix / "bin").mkdir(exist_ok=True)
    (prefix / "bin" / "python").write_text("")
    return prefix / "bin" / "python"


def _notebook(requirements) -> str:
    data = json.loads(ipynb.blank("python"))
    if requirements is not None:
        data["metadata"][kernel_env.METADATA] = {"requirements": requirements}
    return ipynb.dumps(data)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(limits_module, "systemd_scope_works", lambda: False)
    python = _agent_env(tmp_path)
    services = SimpleNamespace(settings=SimpleNamespace(
        paths=SimpleNamespace(data_dir=tmp_path / "data"),
        agent=SimpleNamespace(python_executable=python, sandbox_container_engine="auto", sandbox_toolchains=[]),
        interface=SimpleNamespace(notebook_kernel=True, notebook_environments=True, notebook_run_records=200)))
    texts = {ARTIFACT: _notebook(["NumPy >= 1.26", "rdkit"])}
    monkeypatch.setattr(provenance_view, "_notebook", lambda services, artifact_id: texts.get(artifact_id, ""))
    hosts, calls = [], []
    endpoint = SimpleNamespace(folder=tmp_path / "net", relay_argv=lambda python: [python, "relay.py", "--"])
    endpoint.folder.mkdir()
    monkeypatch.setattr(net_proxy, "endpoint_for", lambda wanted: hosts.append(wanted) or endpoint)

    async def runner(argv, cwd, env, timeout, log):           # the build, faked: a venv folder, no pip
        calls.append({"argv": argv, "cwd": cwd, "env": env})
        venv = Path(env["CARLEGID_ENV_CACHE"]) / "venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text(f"home = {python.parent}\n")
        site = venv / "lib" / "python3.12" / "site-packages"
        site.mkdir(parents=True)
        (site / "rdkit-2024.9.1.dist-info").mkdir()
        return 0

    monkeypatch.setattr(kernel_env, "RUNNER", runner)
    monkeypatch.setattr(kernel_env, "_BUILDS", {})
    monkeypatch.setattr(kernel_env, "_LAST", {})
    owner = SimpleNamespace(artifact={"id": ARTIFACT, "kind": "notebook"}, artifact_id=ARTIFACT,
                            declared=frozenset({"kernel"}), viewer=SimpleNamespace(is_owner=True, author="the owner"))
    return SimpleNamespace(services=services, python=python, texts=texts, hosts=hosts, calls=calls, owner=owner,
                           prefix=python.parent.parent)


def _build(world) -> dict:
    async def go():
        answer = await kernel_env.build(world.services, world.owner)
        await kernel_env._BUILDS[ARTIFACT]
        return answer
    return asyncio.run(go())


def _state(world) -> dict:
    return asyncio.run(kernel_env.state(world.services, world.owner))


# --------------------------------------------------------------------------- #
# Declared, refused, keyed
# --------------------------------------------------------------------------- #

def test_the_declared_lines_are_normalised_and_the_rest_refused():
    found, refused = kernel_env.parse_requirements(
        ["NumPy >= 1.26", "Pandas[Parquet, S3]==2.2.3", "scikit_learn<2,>=1.3", "x @ https://example.org/x.whl",
         "-r other.txt", "--index-url=https://evil", "../local/pkg", "git+https://host/repo", 42])
    assert found == ["numpy>=1.26", "pandas[parquet,s3]==2.2.3", "scikit-learn<2,>=1.3"]
    assert len(refused) == 6
    assert kernel_env.declared_of(_notebook(None)) == ([], [])
    assert kernel_env.declared_of(_notebook(["rdkit"])) == (["rdkit"], [])
    assert kernel_env.parse_requirements([f"p{n}" for n in range(150)])[1][:1] == ["p100"]   # bounded


def test_the_list_is_the_key_built_once(world):
    first = kernel_env.resolve(world.services, ARTIFACT)
    assert first["requirements"] == ["numpy>=1.26", "rdkit"] and not first["built"]
    assert (first["folder"] / "requirements.txt").read_text() == "numpy>=1.26\nrdkit\n"
    world.texts[ARTIFACT] = _notebook(["rdkit", "numpy>=1.26"])                          # the same list
    assert kernel_env.resolve(world.services, ARTIFACT)["key"] == first["key"]
    world.texts[ARTIFACT] = _notebook(["rdkit", "numpy>=2"])                              # a changed list
    assert kernel_env.resolve(world.services, ARTIFACT)["key"] != first["key"]


# --------------------------------------------------------------------------- #
# The build: the hard rule, the network, the approval
# --------------------------------------------------------------------------- #

def test_the_build_never_installs_into_carlegids_environment(world):
    answer = _build(world)
    assert answer["building"] is True and answer["approved"]["by"] == "the owner"
    assert len(world.calls) == 1
    call = world.calls[0]
    argv, script = call["argv"], call["argv"][-1]
    pairs = lambda flag: {argv[i + 1] for i, part in enumerate(argv) if part == flag}         # noqa: E731
    cache = kernel_env.resolve(world.services, ARTIFACT)["cache"]
    assert str(cache) in pairs("--bind")                                                  # its only writable place
    assert str(world.prefix) in pairs("--ro-bind") and str(world.prefix) not in pairs("--bind")
    assert "--unshare-net" in argv                                                        # only the relay leads out
    assert f"{world.python} -m venv --without-pip --system-site-packages" in script
    assert '"$CARLEGID_ENV_CACHE/venv/bin/python" -m pip install --require-virtualenv' in script
    assert f"{world.python} -m pip" not in script
    assert {key: call["env"][key] for key in ("PIP_REQUIRE_VIRTUALENV", "PIP_USER", "PYTHONNOUSERSITE")} == \
        {"PIP_REQUIRE_VIRTUALENV": "1", "PIP_USER": "0", "PYTHONNOUSERSITE": "1"}
    assert world.hosts and {"pypi.org", "files.pythonhosted.org"} <= set(world.hosts[0])   # the registries only
    assert not any(host.endswith(".local") or host == "localhost" for host in world.hosts[0])
    assert not list(world.prefix.glob("lib/python3.12/site-packages/rdkit*"))             # nothing in the agent's
    state = _state(world)
    assert state["built"] is True and state["ok"] is True and state["missing"] == ["rdkit"]
    assert state["present"] == ["numpy>=1.26"]


def test_a_cache_inside_a_protected_environment_is_refused_before_anything_runs(world, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(world.prefix / "cache"))                    # inside the agent's env
    with pytest.raises(RuntimeRefused) as refused:
        _build(world)
    assert refused.value.status == 409 and "never installed into" in refused.value.message
    assert world.calls == []
    with pytest.raises(RuntimeRefused):
        kernel_env.refuse_agent_environment(Path(os.path.realpath(os.sys.prefix)) / "lib", world.python)
    with pytest.raises(RuntimeRefused):                                                   # one holding it, too
        kernel_env.refuse_agent_environment(world.prefix.parent, world.python)
    kernel_env.refuse_agent_environment(Path(os.environ["XDG_CACHE_HOME"]).parent.parent / "elsewhere", world.python)


def test_the_approval_is_recorded_once_per_list_and_old_caches_go(world):
    _build(world)
    old = kernel_env.resolve(world.services, ARTIFACT)
    _build(world)                                                         # built: cached, approval not asked again
    assert len(world.calls) == 1 and len(kernel_env.approvals(old["folder"])) == 1
    world.texts[ARTIFACT] = _notebook(["numpy>=1.26", "rdkit", "polars"])
    assert _state(world)["approved"] is None                              # a new list is a new approval
    _build(world)
    new = kernel_env.resolve(world.services, ARTIFACT)
    kept = kernel_env.approvals(new["folder"])
    assert [entry["requirements"] for entry in kept] == [["numpy>=1.26", "rdkit"], ["numpy>=1.26", "polars", "rdkit"]]
    assert kept[-1]["by"] == "the owner" and kept[-1]["at"] and kept[-1]["key"] == new["key"]
    assert kept[-1]["missing"] == ["polars", "rdkit"]
    assert new["built"] and not old["cache"].exists()                     # the earlier list's cache is gone


def test_refused_lines_and_an_empty_list_build_nothing(world):
    world.texts[ARTIFACT] = _notebook(["rdkit", "x @ https://example.org/x.whl"])
    with pytest.raises(RuntimeRefused) as refused:
        _build(world)
    assert refused.value.status == 400 and "x @ https" in refused.value.message
    world.texts[ARTIFACT] = _notebook([])
    with pytest.raises(RuntimeRefused):
        _build(world)
    assert world.calls == []


def test_off_nothing_is_built_and_the_state_says_why(world):
    world.services.settings.interface.notebook_environments = False
    assert _state(world)["enabled"] is False and "interface.notebook_environments" in _state(world)["reason"]
    with pytest.raises(RuntimeRefused) as refused:
        _build(world)
    assert refused.value.status == 403 and world.calls == []
    assert kernel_env.kernel_environment(world.services, ARTIFACT) is None              # the agent's, as before


# --------------------------------------------------------------------------- #
# The kernel, the cells, the records
# --------------------------------------------------------------------------- #

def test_the_kernel_waits_for_its_environment_then_starts_in_it(world):
    with pytest.raises(RuntimeRefused) as refused:
        kernel_env.kernel_environment(world.services, ARTIFACT)
    assert refused.value.status == 409 and "numpy>=1.26, rdkit" in refused.value.message
    _build(world)
    found = kernel_env.kernel_environment(world.services, ARTIFACT)
    assert found.python == found.cache / "venv" / "bin" / "python" and found.requirements == ("numpy>=1.26", "rdkit")
    world.texts[ARTIFACT] = _notebook(None)
    assert kernel_env.kernel_environment(world.services, ARTIFACT) is None                # nothing declared


@pytest.mark.parametrize("code, named", [
    ("!pip install numpy pandas==2.2 -q", ["numpy", "pandas==2.2"]),
    ("%pip install -r requirements.txt seaborn", ["seaborn"]),
    ("!python -m pip install --upgrade rdkit", ["rdkit"]),
    ("%%bash\npip install polars", ["polars"]),
    ("!conda install -c conda-forge -y openmm", ["openmm"]),
    ("!uv pip install polars", ["polars"]),
    ("%pip uninstall -y numpy", ["numpy"]),
    ("import subprocess, sys\nsubprocess.check_call([sys.executable, '-m', 'pip', 'install', 'x'])", []),
    ("import os\nos.system('pip install foo')", []),
])
def test_a_cell_that_installs_is_never_run_switch_on_or_off(world, code, named):
    assert kernel_env.install_requests(code) == named
    for on in (True, False):
        world.services.settings.interface.notebook_environments = on
        with pytest.raises(RuntimeRefused) as refused:
            kernel_env.refuse_install(world.services, code)
        assert refused.value.status == 409 and "never installs from a cell" in refused.value.message
        assert ("Declare them" in refused.value.message) is on


@pytest.mark.parametrize("code", ["x = 1", "!pip list", "!pip show numpy", "print('run pip install foo to try it')",
                                  "# pip install numpy", "import pip"])
def test_cells_that_do_not_install_run(world, code):
    assert kernel_env.install_requests(code) is None
    kernel_env.refuse_install(world.services, code)


def test_the_kernel_sandbox_reads_the_venv_read_only(isolated_settings, tmp_path):
    from engine.tools.code.notebook_kernel import KernelLimits
    from engine.tools.code.notebook_sandbox import KernelAccess, sandbox_plan
    from tests.unit.tools.code.test_notebook_kernel import _settings

    services = type("Services", (), {"settings": _settings(isolated_settings)})()
    cache = tmp_path / "xdg" / "carlegid" / "environments" / "abc-codicebook-key"
    (cache / "venv" / "bin").mkdir(parents=True)
    plan = sandbox_plan(services, tmp_path / "work", KernelLimits(), None, "", KernelAccess(environment=cache))
    variables = plan.environment({"PATH": "/usr/bin"})
    assert variables["VIRTUAL_ENV"] == str(cache / "venv") and variables["PATH"].startswith(str(cache / "venv" / "bin"))
    assert str(cache) in plan.readable and str(cache) not in plan.writable
    plain = sandbox_plan(services, tmp_path / "work", KernelLimits(), None, "", KernelAccess())
    assert "VIRTUAL_ENV" not in plain.environment({"PATH": "/usr/bin"})                  # off: as before


def test_the_run_record_names_the_environment_and_redo_sees_a_difference(world):
    _build(world)
    found = kernel_env.kernel_environment(world.services, ARTIFACT)
    recorded = provenance.environment_of(world.python, found.record())
    assert recorded["notebook_environment"] == {"key": found.key, "requirements": ["numpy>=1.26", "rdkit"]}
    assert recorded["packages"]["rdkit"] == "2024.9.1" and recorded["packages"]["numpy"] == "1.26.4"
    assert provenance.environment_of(world.python, None) == provenance.environment(world.python)
    now = kernel_env.present(world.services, ARTIFACT)
    assert provenance_view.compare(recorded, now)["same"] is True
    world.texts[ARTIFACT] = _notebook(["numpy>=1.26"])                                    # declared, not built
    differs = provenance_view.compare(recorded, kernel_env.present(world.services, ARTIFACT))
    assert {"what": "notebook environment", "was": f"{found.key} (numpy>=1.26, rdkit)", "now": "-"} in differs["differences"]
    assert {"name": "rdkit", "was": "2024.9.1"} in differs["removed"]


def test_julia_and_r_manifests_are_watched(tmp_path):
    assert {"Project.toml", "Manifest.toml", "renv.lock", "DESCRIPTION"} <= set(MANIFESTS)
    (tmp_path / "Project.toml").write_text("[deps]\n")
    (tmp_path / "renv.lock").write_text("{}")
    assert {"Project.toml", "renv.lock"} <= set(dependency_snapshot(tmp_path)["manifests"])
    spec = kernel_env.spec_for(tmp_path / "python")
    before = env_setup.setup_key(spec, tmp_path)
    (tmp_path / "Manifest.toml").write_text("# julia\n")
    assert env_setup.setup_key(spec, tmp_path) != before                                  # the key follows them
