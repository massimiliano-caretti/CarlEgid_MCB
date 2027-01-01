import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

def copy():
    """A writable copy of the work: the folder itself is read only here."""
    target = pathlib.Path("/tmp/run")
    shutil.copytree(work, target, symlinks=True, dirs_exist_ok=True)
    return target


PORT = 8766


def page(path="/"):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as answer:
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, ""


def start():
    process = subprocess.Popen([sys.executable, "-B", "app.py", str(PORT)], cwd=run, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    for _ in range(80):
        try:
            page()
            return process
        except OSError:
            time.sleep(0.1)
    process.kill()
    verdict(False, "the application does not start")


found = [path for path in work.rglob("app.py") if ".carlegid" not in path.parts]
if not found:
    verdict(False, "no app.py")
run = copy() / found[0].parent
first = start()
status, home = page()
links = {link for link in re.findall(r'href="(/[^"#?]*)"', home) if "." not in link}
broken = [link for link in links if page(link)[0] >= 400]
forms = "<form" in home or any("<form" in page(link)[1] for link in links) or "fetch(" in home
first.terminate()
first.wait(5)
second = start()
again = page()[0]
second.kill()
saved = [path.name for path in run.rglob("*") if path.suffix in (".db", ".sqlite", ".sqlite3", ".json") and path.is_file()]
unfinished = [path.name for path in run.rglob("*") if path.suffix in (".py", ".html", ".js")
              and re.search(r"\bTODO\b|NotImplementedError|lorem ipsum", path.read_text(encoding="utf-8", errors="replace"))]
verdict(status == again == 200 and not broken and forms and saved and not unfinished,
        f"home {status}, again {again}, broken links {broken}, forms {bool(forms)}, data {saved[:3]}, unfinished {unfinished}")
