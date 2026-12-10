"""
PC-8.7: what a change does to the contracts others rely on, read from the original and the current text of the
changed files (pure functions: ast and regular expressions, no I/O). targeted_checks.py runs the checks they choose.

  change_kinds(request, changed)        {"api", "migration", "refactor"} of a turn: an API (route / view / handler
                                        files or route decorators), a migration (migrations/, alembic/versions/, .sql,
                                        a migrat* file), a refactor (the request asks for one and is no bug / feature)
  signature_changes(original, current)  public functions, classes and methods removed, or whose parameters no longer
                                        accept the old calls (a parameter removed or renamed, a new one required, the
                                        order changed, *args / **kwargs dropped)
  permission_changes(rel, orig, cur)    an endpoint that lost the permission check it had (a decorator, a Depends /
                                        Security parameter, a guard call), or a new endpoint without the check its
                                        neighbours in the same file use; Python (ast) and Express-style JS routes
  recovery(rel, text)                   a migration's way back: (True, how) | (False, why not) | (None, unknown format)
"""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

API_PATH = re.compile(r"(^|/)(api|apis|routes?|routers?|endpoints?|handlers?|controllers?|views?|resources?|graphql|"
                      r"rpc)(/|\.[a-z]+$)", re.IGNORECASE)
ROUTE_DECORATOR = re.compile(r"\.(route|get|post|put|patch|delete|api_route|websocket)\(|\bapi_view\b|\baction\(")
JS_ROUTE = re.compile(r"\b(?:app|router|server|api)\.(get|post|put|patch|delete|all)\(\s*(['\"`])([^'\"`]+)\2\s*,"
                      r"(.*)$")
MIGRATION_PATH = re.compile(r"(^|/)(migrations?|alembic|versions|db/migrate|migrate)/|migrat\w*\.\w+$|\.sql$",
                            re.IGNORECASE)
GUARD = re.compile(r"login_required|permission|requires?_?(auth|login|owner|admin|role|scope|user)\w*|owner_only|"
                   r"admin_only|jwt_required|auth_required|IsAuthenticated|authenticated|Security\(|roles?_required|"
                   r"has_(role|perm)\w*|authori[sz]e\w*|ensure_?(owner|admin|auth|logged)\w*|current_user|"
                   r"check_access|verify_?(token|user|owner)\w*|\bauth(_?middleware|_?guard)?\b|abort\(\s*40[13]|"
                   r"status_code\s*=\s*40[13]|HTTP_40[13]", re.IGNORECASE)
DOWN_FUNCTION = re.compile(r"^\s*(?:async\s+)?def (downgrade|down|rollback|revert|backwards?|unapply)\b|"
                           r"\bexports\.down\b|^\s*(?:async\s+)?down\s*[:(]|\bdown:\s*(?:async\s*)?(?:function|\()",
                           re.MULTILINE)
SQL_DOWN = re.compile(r"--\s*(\+migrate|\+goose)?\s*down\b|--\s*rollback", re.IGNORECASE)


def change_kinds(request_text: str, changed: list[str], texts: dict[str, str] | None = None) -> list[str]:
    """The kinds of the change (sorted): api, migration, refactor; texts = current text of changed files."""
    kinds: set[str] = set()
    texts = texts or {}
    for relative in changed:
        if MIGRATION_PATH.search(relative):
            kinds.add("migration")
        elif API_PATH.search(relative) or ROUTE_DECORATOR.search(texts.get(relative, "")) or any(
                JS_ROUTE.search(line) for line in texts.get(relative, "").splitlines()):
            kinds.add("api")
    from engine.coding.analysis.localization.turn import refactor_only
    if refactor_only(request_text):
        kinds.add("refactor")
    return sorted(kinds)


# --------------------------------------------------------------------------- #
# Signatures
# --------------------------------------------------------------------------- #

def _parse(text: str | None) -> ast.Module | None:
    try:
        return ast.parse(text or "")
    except (SyntaxError, ValueError, RecursionError):
        return None


def _params(function: ast.FunctionDef | ast.AsyncFunctionDef, method: bool) -> dict:
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    if method and positional and not any(isinstance(d, ast.Name) and d.id == "staticmethod"
                                         for d in function.decorator_list):
        positional = positional[1:]                     # self / cls
    required = len(positional) - len(args.defaults)
    kw_required = [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
    return {"positional": [a.arg for a in positional], "required": max(0, required),
            "keyword": [a.arg for a in args.kwonlyargs], "kw_required": kw_required,
            "varargs": args.vararg is not None, "varkw": args.kwarg is not None}


def public_signatures(text: str | None) -> dict[str, dict]:
    """{"name" | "Class.method" | "Class": parameters} of the public top-level API of a Python module."""
    tree = _parse(text)
    found: dict[str, dict] = {}
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body if tree is not None else []:
        if isinstance(node, functions) and not node.name.startswith("_"):
            found[node.name] = _params(node, False)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            found[node.name] = {"class": True}
            for child in node.body:
                if isinstance(child, functions) and (not child.name.startswith("_") or child.name == "__init__"):
                    key = node.name if child.name == "__init__" else f"{node.name}.{child.name}"
                    found[key] = _params(child, True)
    return found


def _incompatible(old: dict, new: dict) -> str:
    if old.get("class") or new.get("class"):
        return ""
    if old["varargs"] and not new["varargs"]:
        return "no longer accepts *args"
    if old["varkw"] and not new["varkw"]:
        return "no longer accepts **kwargs"
    for index, name in enumerate(old["positional"]):
        if index >= len(new["positional"]):
            if not new["varargs"]:
                return f"parameter {name!r} removed"
        elif new["positional"][index] != name and not new["varkw"]:
            return f"parameter {name!r} renamed or moved (now {new['positional'][index]!r})"
    if new["required"] > old["required"]:
        name = new["positional"][new["required"] - 1]
        return (f"parameter {name!r} no longer has a default" if name in old["positional"]
                else f"new required parameter {name!r}")
    for name in old["keyword"]:
        if name not in new["keyword"] and name not in new["positional"] and not new["varkw"]:
            return f"keyword {name!r} removed"
    added = [k for k in new["kw_required"] if k not in old["keyword"]]
    return f"new required keyword {added[0]!r}" if added else ""


def signature_changes(original: str | None, current: str | None) -> list[dict]:
    """[{"symbol", "change": removed | incompatible, "detail"}] of a Python module ([] for a new module)."""
    if original is None:
        return []
    before, after = public_signatures(original), public_signatures(current)
    changes = []
    for name, old in before.items():
        new = after.get(name)
        if new is None:
            changes.append({"symbol": name, "change": "removed", "detail": f"{name} removed"})
            continue
        detail = _incompatible(old, new)
        if detail:
            changes.append({"symbol": name, "change": "incompatible", "detail": f"{name}: {detail}"})
    return changes


# --------------------------------------------------------------------------- #
# Permissions
# --------------------------------------------------------------------------- #

def _python_endpoints(text: str | None, relative: str) -> dict[str, set[str]]:
    """{endpoint function: the guard markers it carries} (decorators, parameters, its body)."""
    tree = _parse(text)
    found: dict[str, set[str]] = {}
    views_file = PurePosixPath(relative).name == "views.py" or "views" in PurePosixPath(relative).parts[:-1]
    for node in tree.body if tree is not None else []:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decorators = " ".join(ast.unparse(d) for d in node.decorator_list)
        first = node.args.args[0].arg if node.args.args else ""
        if not (ROUTE_DECORATOR.search(decorators) or (views_file and first == "request")):
            continue
        source = ast.unparse(node)
        found[node.name] = {m.group(0).lower() for m in GUARD.finditer(source)}
    return found


def _js_endpoints(text: str | None) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for line in (text or "").splitlines():
        match = JS_ROUTE.search(line)
        if match:
            found[f"{match.group(1).upper()} {match.group(3)}"] = {m.group(0).lower() for m in
                                                                   GUARD.finditer(match.group(4))}
    return found


def permission_changes(relative: str, original: str | None, current: str | None) -> list[dict]:
    """[{"symbol", "change": guard_removed | unguarded_new, "detail"}] of one changed file (see the docstring)."""
    reader = _python_endpoints if relative.endswith(".py") else (lambda text, _rel: _js_endpoints(text))
    before, after = reader(original, relative), reader(current, relative)
    changes = []
    for name, guards in after.items():
        old = before.get(name)
        if old is not None and old - guards:
            changes.append({"symbol": name, "change": "guard_removed",
                            "detail": f"{name} lost {', '.join(sorted(old - guards))}"})
        elif old is None and not guards:
            neighbours = list(before.values())          # the file's endpoints as they were before the turn
            if neighbours and sum(1 for g in neighbours if g) * 2 > len(neighbours):
                changes.append({"symbol": name, "change": "unguarded_new",
                                "detail": f"{name} is new and has no permission check; its neighbours have one"})
    return changes


def endpoints_count(relative: str, text: str | None) -> int:
    return len(_python_endpoints(text, relative) if relative.endswith(".py") else _js_endpoints(text))


# --------------------------------------------------------------------------- #
# Migrations
# --------------------------------------------------------------------------- #

def _django_irreversible(text: str) -> str:
    tree = _parse(text)
    for node in ast.walk(tree) if tree is not None else []:
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            keywords = {k.arg for k in node.keywords}
            if name == "RunPython" and len(node.args) < 2 and "reverse_code" not in keywords:
                return "RunPython without reverse_code"
            if name == "RunSQL" and len(node.args) < 2 and "reverse_sql" not in keywords:
                return "RunSQL without reverse_sql"
    return ""


def _empty_downgrade(text: str) -> bool:
    tree = _parse(text)
    for node in tree.body if tree is not None else []:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "downgrade":
            body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            return all(isinstance(s, ast.Pass) for s in body) or not body
    return False


def recovery(relative: str, text: str | None, siblings: list[str] | None = None) -> tuple[bool | None, str]:
    """(True, how) when the migration has a way back, (False, why not), (None, "") for an unknown format."""
    text = text or ""
    if relative.endswith(".sql"):
        stem = PurePosixPath(relative).name.replace(".up.sql", "").replace(".sql", "")
        if SQL_DOWN.search(text) or any(s.endswith((f"{stem}.down.sql", "down.sql")) for s in siblings or []):
            return True, "down section or down file"
        return False, "no down section and no .down.sql file"
    if "class Migration" in text and "operations" in text:
        why = _django_irreversible(text)
        return (False, why) if why else (True, "Django operations are reversible")
    if re.search(r"^\s*def upgrade\b", text, re.MULTILINE):
        if not re.search(r"^\s*def downgrade\b", text, re.MULTILINE):
            return False, "upgrade() without downgrade()"
        return (False, "downgrade() does nothing") if _empty_downgrade(text) else (True, "downgrade()")
    if DOWN_FUNCTION.search(text):
        return True, "a down / rollback function"
    if re.search(r"^\s*(?:async\s+)?def (up|upgrade|migrate\w*)\b|\bexports\.up\b|^\s*(?:async\s+)?up\s*[:(]",
                 text, re.MULTILINE):
        return False, "no down / rollback function next to the migration"
    return None, ""


__all__ = ["change_kinds", "endpoints_count", "permission_changes", "public_signatures", "recovery",
           "signature_changes"]
