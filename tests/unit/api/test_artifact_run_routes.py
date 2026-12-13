"""
"Run" of a code artifact (docs/ARTIFACTS.md §7 "Run"): the runner page and the local Pyodide served by the page route
(engine/api/routes/files/artifact_run.py, engine/assistant/artifacts/run/):
  - the runner page carries the Pyodide folder and whether the copy is there, under a policy that sandboxes it,
    allows WebAssembly and connects only to the Pyodide folder;
  - a Pyodide file is served as static, immutable bytes with CORS for the opaque runner, only from its own folder and
    for the pinned version; anything else (another version, a path, a hidden file, a link out) is 404;
  - interface.artifact_run off: 404 everywhere; the runtime config says on / limits / python.
"""

from __future__ import annotations

from engine.assistant.artifacts.run import pyodide, runner
from tests.unit.api.test_artifact_routes import _page
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _fake_copy(data_dir):
    place = pyodide.folder(data_dir)
    place.mkdir(parents=True)
    for name in pyodide.REQUIRED:
        (place / name).write_bytes(b"x" if not name.endswith(".json") else b"{}")
    (place / "numpy-2.whl").write_bytes(b"PK")
    (place / ".hidden").write_bytes(b"secret")
    return place


def test_the_runner_page_names_pyodide_and_says_when_it_is_missing(isolated_settings):
    with _client() as client:
        page = _page(client, "/a/_run/runner.html")
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert f'data-pyodide="/a/_pyodide/{pyodide.VERSION}/"' in page.text and 'data-ready="0"' in page.text
        assert pyodide.FETCH_COMMAND in page.text
        policy = page.headers["content-security-policy"]
        assert policy.startswith("sandbox allow-scripts;") and "allow-same-origin" not in policy
        assert "connect-src http://testserver/a/_pyodide/;" in policy and "'wasm-unsafe-eval'" in policy
        assert "worker-src blob:" in policy and "frame-src 'none'" in policy and "form-action 'none'" in policy
        assert _page(client, "/a/_run/worker.js").headers["content-type"].startswith("text/javascript")
        for wrong in ("/a/_run/other.js", "/a/_run/sub/runner.js", "/a/_pyodide/0.0.1/pyodide.js",
                      f"/a/_pyodide/{pyodide.VERSION}/pyodide.js"):
            assert _page(client, wrong).status_code == 404, wrong
        _fake_copy(isolated_settings.paths.data_dir)
        assert 'data-ready="1"' in _page(client, "/a/_run/runner.html").text


def test_pyodide_files_are_static_immutable_and_only_its_own(isolated_settings, tmp_path):
    place = _fake_copy(isolated_settings.paths.data_dir)
    (tmp_path / "outside.txt").write_text("outside")
    (place / "link.js").symlink_to(tmp_path / "outside.txt")
    with _client() as client:
        wasm = _page(client, f"/a/_pyodide/{pyodide.VERSION}/pyodide.asm.wasm")
        assert wasm.status_code == 200 and wasm.headers["content-type"] == "application/wasm"
        assert wasm.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert wasm.headers["access-control-allow-origin"] == "*" and wasm.headers["content-security-policy"].startswith("sandbox")
        assert _page(client, f"/a/_pyodide/{pyodide.VERSION}/numpy-2.whl").status_code == 200
        for wrong in (".hidden", "link.js", "missing.js", "sub/pyodide.js", "..%2Fx"):
            assert _page(client, f"/a/_pyodide/{pyodide.VERSION}/{wrong}").status_code == 404, wrong


def test_off_means_404_and_the_runtime_config_carries_the_limits(isolated_settings):
    with _client() as client:
        assert _ok(client.get("/api/config"))["artifact_run"] == {"on": True, "seconds": 60, "memory_mb": 1024,
                                                                  "python": False}
        isolated_settings.interface.artifact_run = False
        assert _page(client, "/a/_run/runner.html").status_code == 404
    assert runner.limits(isolated_settings)["on"] is False


def test_limits_are_clamped():
    class Interface:
        artifact_run_seconds = 100000
        artifact_run_memory_mb = "nope"

    class Settings:
        interface = Interface()

    assert runner.limits(Settings()) == {"on": True, "seconds": runner.MAX_SECONDS, "memory_mb": runner.DEFAULT_MEMORY_MB}
    assert runner.policy("https://pc:8782", "https://pc:8781").endswith("frame-ancestors https://pc:8781")
