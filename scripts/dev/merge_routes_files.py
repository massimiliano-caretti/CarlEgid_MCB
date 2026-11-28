"""
Resolve a conflicted engine/api/routes/files/files.py: main's version (ours), plus every top-level function the branch adds
(inserted before the first route after the describers) and its new names in the upload_describers() list.

    python scripts/dev/merge_routes_files.py <branch>
"""
import ast
import re
import subprocess
import sys
from pathlib import Path

PATH = "engine/api/routes/files/files.py"
branch = sys.argv[1]
ours = subprocess.run(["git", "show", f"HEAD:{PATH}"], capture_output=True, text=True, check=True).stdout
theirs = subprocess.run(["git", "show", f"{branch}:{PATH}"], capture_output=True, text=True, check=True).stdout


def top_functions(source):
    return {n.name: n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


ours_functions = top_functions(ours)
lines = theirs.splitlines(keepends=True)
added = []
for name, node in top_functions(theirs).items():
    if name not in ours_functions:
        start = (node.decorator_list[0].lineno if node.decorator_list else node.lineno) - 1
        added.append((name, "".join(lines[start:node.end_lineno])))
if any(text.lstrip().startswith("@router") for _, text in added):
    print("a new ROUTE is in the branch: insert it by hand")
anchor = '@router.get("/by-path")'
cut = ours.index(anchor)
merged = ours[:cut] + "".join(text.rstrip("\n") + "\n\n\n" for _, text in added) + ours[cut:]
# their describer names, appended to our list
listed = re.findall(r"^\s+(describe_\w+),", merged, re.M)
theirs_listed = re.findall(r"\b(describe_\w+_upload)\b", theirs[theirs.index("def upload_describers"):theirs.index("def upload_describers") + 2000])
new_names = [n for n in dict.fromkeys(theirs_listed) if n not in listed and n in {a for a, _ in added} | set(ours_functions)]
if new_names:
    close = merged.index("    ]\n", merged.index("def upload_describers"))
    # before the last entry (the musicians' files describer must stay last)
    last = merged.rindex("\n        describe_", 0, close) + 1
    merged = merged[:last] + "".join(f"        {n},\n" for n in new_names) + merged[last:]
Path(PATH).write_text(merged)
print("added functions:", [a for a, _ in added], "describers:", new_names)
