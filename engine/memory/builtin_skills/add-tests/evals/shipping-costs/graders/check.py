import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import shutil
import subprocess

def copy():
    """A writable copy of the work: the folder itself is read only here."""
    target = pathlib.Path("/tmp/run")
    shutil.copytree(work, target, symlinks=True, dirs_exist_ok=True)
    return target


MISTAKES = (("peso_kg <= 2:", "peso_kg < 2:"), ("peso_kg <= 10:", "peso_kg < 10:"), ("peso_kg > 50", "peso_kg >= 50"),
            ("extra += 1", "extra += 0"), ("totale += 300", "totale += 0"), ("peso_kg <= 0", "peso_kg < 0"))


def green(folder):
    return subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], cwd=folder,
                          capture_output=True, timeout=20).returncode == 0


run = copy()
program = next(iter(run.rglob("spedizioni.py")))
source = program.read_text(encoding="utf-8")
if not all(old in source for old, _ in MISTAKES):
    verdict(False, "spedizioni.py was changed")
if not green(run):
    verdict(False, "no tests, or they do not pass on the program")
caught = 0
for old, new in MISTAKES:
    program.write_text(source.replace(old, new), encoding="utf-8")
    caught += not green(run)
verdict(caught >= 5, f"{caught} of {len(MISTAKES)} planted mistakes caught")
