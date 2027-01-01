"""
Scripts of the API cards that run in the PROJECT's interpreter (engine/coding/assist/api_cards.py): the import guard
put before them without an isolated sandbox, RESOLVE_SCRIPT (one JSON line per name) and VERSIONS_SCRIPT.
"""

from __future__ import annotations

import textwrap


# Import guard put before a script that runs WITHOUT an isolated sandbox (`python -I`, GUARD_VARIABLE = the project
# root): a meta path finder in front of the others lets through only modules that live in the standard library or
# in an installed site-packages folder outside the project; anything else raises ImportBlocked (an ImportError),
# which the scripts report as "not imported" instead of "missing".
GUARD_VARIABLE = "CARLEGID_IMPORT_GUARD_ROOT"
GUARD_PRELUDE = textwrap.dedent('''
    import os as _g_os, sys as _g_sys
    class ImportBlocked(ImportError):
        pass
    def _g_install():
        import importlib.abc, site, sysconfig
        root = _g_os.environ.get("CARLEGID_IMPORT_GUARD_ROOT", "")
        if not root:
            return
        root = _g_os.path.realpath(root)
        def inside(path, base):
            return path == base or path.startswith(base.rstrip(_g_os.sep) + _g_os.sep)
        allowed = set()
        paths = sysconfig.get_paths()
        for key in ("stdlib", "platstdlib", "purelib", "platlib"):
            if paths.get(key):
                allowed.add(_g_os.path.realpath(paths[key]))
        try:
            allowed.update(_g_os.path.realpath(p) for p in site.getsitepackages())
        except Exception:
            pass
        allowed.update(_g_os.path.realpath(p) for p in _g_sys.path
                       if p and ("site-packages" in p or "dist-packages" in p))
        allowed = [p for p in allowed if not inside(p, root)]
        class Guard(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                spec = None
                for finder in _g_sys.meta_path:
                    find = getattr(finder, "find_spec", None)
                    if finder is self or find is None:
                        continue
                    spec = find(name, path, target)
                    if spec is not None:
                        break
                if spec is None or spec.origin in ("built-in", "frozen"):
                    return spec
                places = ([spec.origin] if spec.origin else []) + list(spec.submodule_search_locations or [])
                if not places:
                    raise ImportBlocked("not imported without an isolated sandbox: " + name)
                for place in places:
                    real = _g_os.path.realpath(place)
                    if inside(real, root) or not any(inside(real, base) for base in allowed):
                        raise ImportBlocked("not imported without an isolated sandbox: " + name)
                return spec
        _g_sys.meta_path.insert(0, Guard())
    _g_install()
''')

# Runs in the PROJECT's interpreter. Input on stdin: [{"name": dotted, "soft": bool}]. Output: one JSON line per
# name on the original stdout (imports that print are redirected to stderr, which the caller discards).
RESOLVE_SCRIPT = textwrap.dedent('''
    import abc, ast, difflib, importlib, inspect, json, os, re, sys, textwrap, warnings
    warnings.simplefilter("ignore")
    OUT = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    try:
        from importlib import metadata as MD
    except Exception:
        MD = None
    STDLIB = set(getattr(sys, "stdlib_module_names", ())) | set(sys.builtin_module_names)
    DISTS = None

    def emit(record):
        OUT.write(json.dumps(record) + "\\n")
        OUT.flush()

    def version_of(top):
        global DISTS
        if MD is not None:
            try:
                return MD.version(top)
            except Exception:
                pass
            try:
                if DISTS is None:
                    DISTS = MD.packages_distributions() if hasattr(MD, "packages_distributions") else {}
                for dist in DISTS.get(top, [])[:1]:
                    return MD.version(dist)
            except Exception:
                pass
        value = getattr(sys.modules.get(top), "__version__", "")
        return value if isinstance(value, str) else ""

    def kind_of(obj):
        if inspect.ismodule(obj):
            return "module"
        if inspect.isclass(obj):
            return "class"
        if inspect.isfunction(obj):
            return "function"
        if inspect.ismethod(obj):
            return "method"
        if inspect.isbuiltin(obj):
            return "builtin"
        return type(obj).__name__

    def public(obj, limit):
        try:
            return [m for m in dir(obj) if not m.startswith("_")][:limit]
        except Exception:
            return []

    DYNAMIC = re.compile(r"setattr\\s*\\(|__dict__|\\bvars\\s*\\(|__getattr__|__setattr__|Namespace\\b")
    PLAIN_METACLASSES = (type, abc.ABCMeta)

    def blocked(exc):
        """The import guard refused a module somewhere in the exception chain."""
        seen = 0
        while exc is not None and seen < 10:
            if type(exc).__name__ == "ImportBlocked":
                return True
            exc, seen = exc.__cause__ or exc.__context__, seen + 1
        return False

    def stores_attribute(source, attr):
        """`self.attr` / `cls.attr` assigned anywhere in a method (tuple targets, for / with targets, augmented)."""
        try:
            tree = ast.parse(textwrap.dedent(source))
        except Exception:
            return False
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            arguments = [*node.args.posonlyargs, *node.args.args]
            if not arguments:
                continue
            first = arguments[0].arg
            for inner in ast.walk(node):
                if isinstance(inner, ast.Attribute) and isinstance(inner.ctx, ast.Store) and inner.attr == attr \\
                        and isinstance(inner.value, ast.Name) and inner.value.id == first:
                    return True
        return False

    def declared_field(klass, attr):
        if attr in (getattr(klass, "__annotations__", None) or {}):
            return True
        slots = getattr(klass, "__slots__", ()) or ()
        if attr in ((slots,) if isinstance(slots, str) else slots):
            return True
        for name in ("__dataclass_fields__", "model_fields", "__fields__"):
            fields = getattr(klass, name, None)
            if isinstance(fields, dict) and attr in fields:
                return True
        return any(getattr(a, "name", None) == attr for a in (getattr(klass, "__attrs_attrs__", None) or ()))

    def instance_attribute(cls, attr):
        """
        True: attr is set on instances of cls (fields, slots, `self.attr = ...`); False: provably absent (every class
        of the MRO has readable source that never mentions it and nothing creates attributes dynamically);
        None: cannot tell (C classes, __getattr__, setattr, custom metaclasses, the name mentioned somewhere).
        """
        word = re.compile(r"(?<![\\w])" + re.escape(attr) + r"(?![\\w])")
        unknown = type(cls) not in PLAIN_METACLASSES
        for klass in getattr(cls, "__mro__", ()):
            if klass is object:
                continue
            if declared_field(klass, attr):
                return True
            if "__getattr__" in vars(klass) or "__getattribute__" in vars(klass):
                unknown = True
            try:
                source = inspect.getsource(klass)
            except Exception:
                unknown = True
                continue
            if stores_attribute(source, attr):
                return True
            if word.search(source) or DYNAMIC.search(source):
                unknown = True
        return None if unknown else False

    def import_longest(parts):
        """(module, prefix length, error): the longest importable prefix; error = why a LONGER prefix that
        exists as a module failed to import (None when the longer prefixes are simply not modules)."""
        failure = None
        for used in range(len(parts), 0, -1):
            prefix = ".".join(parts[:used])
            try:
                return importlib.import_module(prefix), used, failure
            except BaseException as exc:
                if blocked(exc):
                    raise
                missing = getattr(exc, "name", None) if isinstance(exc, ModuleNotFoundError) else None
                if missing and (missing == prefix or prefix.startswith(missing + ".")):
                    continue                             # this prefix (or its parent) is not a module
                failure = failure or exc                 # a real module that fails to import here
        return None, 0, failure

    def resolve(item):
        name, soft = item.get("name", ""), bool(item.get("soft"))
        parts = name.split(".")
        top = parts[0]
        info = {"name": name, "top": top, "stdlib": top in STDLIB}
        try:
            module, used, failure = import_longest(parts)
        except BaseException as exc:
            info.update(status="unknown", error=str(exc)[:200])
            return info
        if module is None:
            info["status"] = "import-error" if failure is not None else "no-module"
            error = failure or ModuleNotFoundError("No module named " + repr(top))
            info["error"] = (type(error).__name__ + ": " + str(error))[:200]
            return info
        if failure is not None:
            # e.g. django.contrib.auth.models: a real submodule that needs the application set up: cannot tell
            info.update(status="unknown", error=(type(failure).__name__ + ": " + str(failure))[:200])
            return info
        info["version"] = "" if info["stdlib"] else version_of(top)
        obj, parent = module, ".".join(parts[:used])
        for attr in parts[used:]:
            try:
                child = getattr(obj, attr)
            except AttributeError as exc:
                if blocked(exc):
                    info["status"] = "unknown"
                    return info
                if inspect.isclass(obj) or not inspect.ismodule(obj):
                    if soft and not inspect.isclass(obj):
                        info["status"] = "unknown"       # X(...).attr where X is not a class: type unknown
                        return info
                    found = instance_attribute(obj if inspect.isclass(obj) else type(obj), attr)
                    if found and inspect.isclass(obj):
                        info.update(status="ok", kind="instance attribute")
                        return info
                    if found is not False:
                        info["status"] = "unknown"
                        return info
                members = public(obj, 400)
                info.update(status="missing", parent=parent, missing=attr, parent_kind=kind_of(obj),
                            similar=difflib.get_close_matches(attr, members, n=4, cutoff=0.6), members=members[:40])
                return info
            except BaseException as exc:                 # a lazy import or a property that fails: cannot tell
                info.update(status="unknown", error=str(exc)[:200])
                return info
            obj, parent = child, parent + "." + attr
        info["status"] = "ok"
        info["kind"] = kind_of(obj)
        info["callable"] = callable(obj)
        if callable(obj) or inspect.ismodule(obj):
            try:
                signature = inspect.signature(obj)
                info["signature"] = str(signature)[:400]
                kinds = inspect.Parameter
                info["params"] = [p.name for p in signature.parameters.values()
                                  if p.kind in (kinds.POSITIONAL_OR_KEYWORD, kinds.KEYWORD_ONLY)]
                info["var_keyword"] = any(p.kind == kinds.VAR_KEYWORD for p in signature.parameters.values())
            except Exception:
                pass
            doc = (inspect.getdoc(obj) or "").strip()
            info["doc"] = next((line.strip() for line in doc.splitlines() if line.strip()), "")[:200]
        if inspect.isclass(obj):
            info["members"] = [m for m in public(obj, 200) if callable(getattr(obj, m, None))][:30]
        return info

    try:
        items = json.loads(sys.stdin.read() or "[]")
    except Exception:
        items = []
    emit({"python": "%d.%d.%d" % sys.version_info[:3]})
    for item in items:
        try:
            emit(resolve(item))
        except BaseException as exc:
            emit({"name": item.get("name", ""), "status": "unknown", "error": str(exc)[:200]})
''')

# Installed versions of distributions (stdin: list of names) -> one JSON object {name: version}
VERSIONS_SCRIPT = textwrap.dedent('''
    import json, sys
    from importlib import metadata
    found = {}
    for name in json.loads(sys.stdin.read() or "[]"):
        try:
            found[name] = metadata.version(name)
        except Exception:
            pass
    print(json.dumps(found))
''')
