"""
A server run in the foreground by run_python / run_shell (engine/tools/code/server_launch.py).

Live 2026-11-18 (chat 00000000, FACE_TAG): `run_python path=src/web/app.py` (Flask's app.run() under __main__) waited
600 s twice, then the answer said the app was up at http://127.0.0.1:5000 while it had been stopped.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.code import server_launch
from engine.tools.code.execution import RunPythonTool, RunShellTool

FLASK_APP = ("from flask import Flask\napp = Flask(__name__)\n\n@app.route('/')\ndef index():\n    return 'ok'\n\n"
             "if __name__ == '__main__':\n    app.run(host='127.0.0.1', port=5000, debug=True)\n")


@pytest.mark.parametrize("code", [FLASK_APP, "import uvicorn\nuvicorn.run(app, port=8000)\n",
                                  "from http.server import HTTPServer\nHTTPServer(('', 8000), H).serve_forever()\n",
                                  "app.run()\n"])
def test_python_that_serves_is_recognised(code):
    assert server_launch.starts_server(code)


@pytest.mark.parametrize("code", ["# app.run(port=5000) in the docs\nprint(1)\n",
                                  "client = app.test_client()\nprint(client.get('/').status_code)\n",
                                  "subprocess.run(['ls'])\n", "result = runner.run(suite)\n",
                                  "asyncio.run(main(debug=True))\n"])
def test_other_python_is_not(code):
    assert not server_launch.starts_server(code)


@pytest.mark.parametrize("command", ["flask run --port 5000", "cd app && python -m http.server 8000",
                                     "uvicorn main:app --reload", "npm run dev", "npm start", "streamlit run ui.py",
                                     "cd /p && .venv/bin/uvicorn app:app", "PORT=8000 python -m http.server",
                                     "cd web; exec gunicorn app:app"])
def test_foreground_server_lines_are_recognised(command):
    assert server_launch.shell_server(command)


@pytest.mark.parametrize("command", ["nohup flask run &", "npm run build", "npm test", "uvicorn main:app &",
                                     "pip install flask", "python -m pytest",
                                     "cd /p && .venv/bin/pip install opencv-python-headless numpy mcp uvicorn starlette",
                                     "pip install gunicorn flask", "echo run with: uvicorn app:app"])
def test_background_or_other_lines_are_not(command):
    assert not server_launch.shell_server(command)


def test_python_file_that_serves_is_recognised_from_its_folder(tmp_path):
    (tmp_path / "src" / "web").mkdir(parents=True)
    (tmp_path / "src" / "web" / "app.py").write_text(FLASK_APP)
    (tmp_path / "tool.py").write_text("print('hi')\n")
    assert server_launch.shell_script_server("cd x && python src/web/app.py", tmp_path)
    assert not server_launch.shell_script_server("python tool.py", tmp_path)
    assert not server_launch.shell_script_server("nohup python src/web/app.py &", tmp_path)


def test_run_python_and_run_shell_refuse_before_the_dialog(tmp_path):
    context = SimpleNamespace(code_root=tmp_path, project_root=tmp_path, workspace=tmp_path)
    refused = asyncio.run(RunPythonTool().prepare({"code": FLASK_APP, "path": "src/web/app.py"}, context))
    assert refused.startswith("Not run: this script starts a server") and "shell_session action=start" in refused
    assert "python src/web/app.py" in refused
    assert asyncio.run(RunPythonTool().prepare({"code": "print(1)"}, context)) == ""
    shell = asyncio.run(RunShellTool().prepare({"command": "flask run"}, context))
    assert "shell_session action=start" in shell and "check_app" in shell


def test_a_timed_out_server_is_said_stopped():
    live = ("Timed out after 600 seconds: process terminated.\n--- output before the timeout ---\n"
            " * Serving Flask app 'app'\n * Running on http://127.0.0.1:5000\nPress CTRL+C to quit\n")
    note = server_launch.stopped_note(live)
    assert "http://127.0.0.1:5000" in note and "STOPPED" in note
    assert server_launch.stopped_note(" * Running on http://127.0.0.1:5000\n") == ""      # no timeout: nothing said
    assert server_launch.stopped_note("Timed out after 60 seconds: process terminated.\n") == ""
