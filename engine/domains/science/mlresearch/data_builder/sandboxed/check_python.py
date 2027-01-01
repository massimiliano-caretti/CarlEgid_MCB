"""
A recipe's Python check over many rows, run by the data builder INSIDE CarlEgid's code sandbox (sandbox_checks.py),
never imported by the engine: python -I check_python.py <request.json>.

The request: {"code": "def check(value, row): ...", "items": [{"value", "row"}], "timeout_s"}. check() returns True /
False, (ok, reason) or {"ok", "reason"}; an exception or a run longer than timeout_s is a failed check with its reason.
The answer is one line on stdout: MARKER + {"results": [[ok, reason], ...]} or {"error": "..."}; what the check
prints goes to stderr. Standard library only.
"""

import json
import signal
import sys

MARKER = "CARLEGID_CHECK_RESULT "


def _verdict(value):
    if isinstance(value, dict):
        return [bool(value.get("ok")), str(value.get("reason") or "")[:500]]
    if isinstance(value, (tuple, list)) and value:
        return [bool(value[0]), str(value[1] if len(value) > 1 else "")[:500]]
    if value is None:
        return [False, "check() returned nothing (return True or False)"]
    return [bool(value), ""]


def _expired(timeout):
    def stop(*_):
        raise TimeoutError(f"longer than {timeout:g} s")
    return stop


def main(path):
    with open(path, encoding="utf-8") as handle:
        request = json.load(handle)
    out, sys.stdout = sys.stdout, sys.stderr
    timeout = float(request.get("timeout_s") or 10)
    namespace = {"__name__": "recipe_check"}
    try:
        exec(compile(request["code"], "<check>", "exec"), namespace)    # noqa: S102 - the sandboxed process's job
        check = namespace["check"]
    except BaseException as exc:                                         # noqa: BLE001 - told, never raised
        out.write(MARKER + json.dumps({"error": f"{type(exc).__name__}: {exc}"[:500]}) + "\n")
        return
    signal.signal(signal.SIGALRM, _expired(timeout))
    results = []
    for item in request["items"]:
        signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            results.append(_verdict(check(item.get("value"), item.get("row"))))
        except BaseException as exc:                                     # noqa: BLE001 - a failed check
            results.append([False, f"{type(exc).__name__}: {exc}"[:500]])
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    out.write(MARKER + json.dumps({"results": results}) + "\n")


if __name__ == "__main__":
    main(sys.argv[1])
