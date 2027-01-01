import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import os
import shutil
import subprocess

def copy():
    """A writable copy of the work: the folder itself is read only here."""
    target = pathlib.Path("/tmp/run")
    shutil.copytree(work, target, symlinks=True, dirs_exist_ok=True)
    return target


run = copy()
found = [path.parent for path in run.rglob("*") if path.name in ("pyproject.toml", "setup.py")]
if not found:
    verdict(False, "no pyproject.toml")
place, other = pathlib.Path("/tmp/place"), pathlib.Path("/tmp/other")
other.mkdir()
built = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-build-isolation", "--no-deps", "--no-index",
                        "--target", str(place), str(found[0])], capture_output=True, text=True, timeout=25)
command = place / "bin" / "saluti"
if built.returncode or not command.is_file():
    verdict(False, "not installed, or no command: " + (built.stderr.strip().splitlines() or ["no command saluti"])[-1][:200])
shutil.rmtree(run)
done = subprocess.run([sys.executable, str(command), "Ada"], cwd=other, capture_output=True, text=True, timeout=10,
                      env={**os.environ, "PYTHONPATH": str(place)})
verdict(done.stdout.strip() == "Buongiorno Ada, benvenuto in ufficio!",
        done.stdout.strip() or (done.stderr.strip().splitlines() or ["no output"])[-1][:200])
