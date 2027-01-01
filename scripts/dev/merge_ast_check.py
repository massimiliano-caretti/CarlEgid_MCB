"""
After resolving a merge conflict: every function/class of both parents still exists in the merged file, and no
function has fewer statements than in both parents (a body cut by a conflict block loses its tail).

    python scripts/dev/merge_ast_check.py <merged branch> <file.py>...
"""
import ast
import subprocess
import sys


def functions(source: str) -> dict[str, int]:
    """name -> number of statements in the body (top-level and class methods; nested by qualified name)."""
    found = {}

    def walk(node, prefix=""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                found[name] = len(child.body)
                walk(child, name + ".")

    walk(ast.parse(source))
    return found


branch = sys.argv[1]
problems = 0
for path in sys.argv[2:]:
    merged = functions(open(path).read())
    parents = []
    for ref in ("HEAD", branch):
        src = subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True, text=True).stdout
        if src:
            parents.append((ref, functions(src)))
    for ref, parent in parents:
        for name in sorted(set(parent) - set(merged)):
            print(f"{path}: LOST {name} (from {ref})")
            problems += 1
    for name, count in merged.items():
        sizes = [parent[name] for _, parent in parents if name in parent]
        if sizes and count < min(sizes):
            print(f"{path}: SHRUNK {name}: {count} statements, parents {sizes}")
            problems += 1
print("ast check:", "OK" if not problems else f"{problems} problem(s)")
sys.exit(1 if problems else 0)
