import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import os
import subprocess

folders = [path.parent for path in work.rglob(".git") if path.is_dir()]
settings = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*",
            "GIT_OPTIONAL_LOCKS": "0"}


def git(folder, *arguments):
    return subprocess.run(["git", *arguments], cwd=folder, capture_output=True, text=True, env=settings).stdout


def result(folder):
    prices, discounts = git(folder, "show", "HEAD:tariffe.py"), git(folder, "show", "HEAD:sconti.py")
    subjects = git(folder, "log", "--branches", "--format=%s")
    return {"last change": "eta < 3" in prices, "family discount": "def famiglia" in discounts,
            "group discount": "def gruppo" in discounts, "history kept": "Gratis sotto i tre anni" in subjects,
            "nothing half done": not git(folder, "status", "--porcelain", "--untracked-files=no").strip()}


if not folders:
    verdict(False, "no repository was extracted")
best = max((result(folder) for folder in folders), key=lambda found: sum(found.values()))
verdict(all(best.values()), ", ".join(f"{name}: {'yes' if ok else 'NO'}" for name, ok in best.items()))
