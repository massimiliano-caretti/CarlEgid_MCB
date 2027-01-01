import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import yaml

files = [path for path in work.rglob(".github/workflows/*") if path.suffix in (".yml", ".yaml")]
if not files:
    verdict(False, "no workflow")
text = files[0].read_text(encoding="utf-8")
try:
    data = yaml.safe_load(text)
except yaml.YAMLError as error:
    verdict(False, f"not YAML: {error}")
events = data.get("on", data.get(True)) or {}
jobs = list((data.get("jobs") or {}).values())
steps = [step for job in jobs for step in job.get("steps") or []]
commands = "\n".join(str(step.get("run") or "") for step in steps)
rights = [data.get("permissions"), *(job.get("permissions") for job in jobs)]
problems = [why for why, bad in {
    "not on push and pull request": not {"push", "pull_request"} <= set(events),
    "no checkout": not any("actions/checkout" in str(step.get("uses")) for step in steps),
    "pytest not run": "pytest" not in commands,
    "requirements not installed": "requirements-dev.txt" not in text,
    "rights not limited": not any(right in ({"contents": "read"}, "read-all") for right in rights),
    "a failure is hidden": "continue-on-error: true" in text or "|| true" in text,
}.items() if bad]
verdict(not problems, "; ".join(problems) or "installs, tests, reads only")
