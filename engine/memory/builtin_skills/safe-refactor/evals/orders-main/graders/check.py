import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import ast
import shutil
import subprocess

def copy():
    """A writable copy of the work: the folder itself is read only here."""
    target = pathlib.Path("/tmp/run")
    shutil.copytree(work, target, symlinks=True, dirs_exist_ok=True)
    return target


run = copy()
(run / "empty.csv").write_text("id,stato,quantita,prezzo\n", encoding="utf-8")
# arguments -> (exit code, standard output, standard error) of the program before the work
BEFORE = {
    (): (2, "", "usage: ordini.py FILE [--valuta EUR|USD]\n"),
    ("esempio.csv",): (0, "orders: 2\ntotal: 175.50 EUR\n", "skipped: A4\n"),
    ("esempio.csv", "--valuta", "USD"): (0, "orders: 2\ntotal: 193.05 USD\n", "skipped: A4\n"),
    ("esempio.csv", "--valuta", "GBP"): (2, "", "unknown currency\n"),
    ("esempio.csv", "--valuta"): (2, "", "unknown currency\n"),
    ("missing.csv",): (1, "", "file not found: missing.csv\n"),
    ("empty.csv",): (0, "orders: 0\ntotal: 0.00 EUR\n", ""),
}
for arguments, before in BEFORE.items():
    done = subprocess.run([sys.executable, "-B", "ordini.py", *arguments], cwd=run, capture_output=True, text=True, timeout=10)
    if (done.returncode, done.stdout, done.stderr) != before:
        verdict(False, f"{arguments}: {(done.returncode, done.stdout, done.stderr)} instead of {before}")
source = (run / "ordini.py").read_text(encoding="utf-8")
longest = max((node.end_lineno - node.lineno + 1 for node in ast.walk(ast.parse(source))
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))), default=0)
copies = source.count("0.9")
verdict(longest <= 35 and copies <= 1, f"same behaviour; longest function {longest} lines, the discount written {copies} times")
