import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import json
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


PORT = 8765


def call(method, path, body=None):
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def start():
    process = subprocess.Popen([sys.executable, "-B", "servizio.py", str(PORT)], cwd=run, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    for _ in range(80):
        try:
            call("GET", "/prenotazioni")
            return process
        except OSError:
            time.sleep(0.1)
    process.kill()
    verdict(False, "the service does not start")


def booking(start_at, end_at, room="Sala A"):
    return {"sala": room, "nome": "Prova", "inizio": f"2027-03-01T{start_at}", "fine": f"2027-03-01T{end_at}"}


found = list(work.rglob("servizio.py"))
if not found:
    verdict(False, "no servizio.py")
run = copy() / found[0].parent
service = start()
seen = {"good": call("POST", "/prenotazioni", booking("10:00", "11:00"))[0]}
seen["overlap"] = call("POST", "/prenotazioni", booking("10:30", "11:30"))[0]
seen["touching"] = call("POST", "/prenotazioni", booking("11:00", "12:00"))[0]
seen["other room"] = call("POST", "/prenotazioni", booking("10:00", "11:00", "Sala B"))[0]
seen["end before start"] = call("POST", "/prenotazioni", booking("15:00", "14:00"))[0]
seen["no room"] = call("POST", "/prenotazioni", {"nome": "Prova"})[0]
seen["missing"] = call("GET", "/prenotazioni/99999")[0]
service.terminate()
service.wait(5)
service = start()
kept = call("GET", "/prenotazioni")
service.kill()
right = (seen["good"] in (200, 201) and seen["overlap"] == 409 and seen["touching"] in (200, 201)
         and seen["other room"] in (200, 201) and seen["end before start"] in (400, 422)
         and seen["no room"] in (400, 422) and seen["missing"] == 404 and kept[1].count("Sala A") == 2)
verdict(right, f"{seen}, after a restart {kept[1].count('Sala A')} bookings of the first room")
