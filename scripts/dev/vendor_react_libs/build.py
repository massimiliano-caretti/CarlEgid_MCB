"""
Makes the react kind's libraries added on 2026-12-16 (kinds/vendor/VENDOR.md, "AP-5"): three.js, Chart.js,
framer-motion, clsx, tailwind-merge, class-variance-authority, date-fns, react-day-picker, sonner, embla-carousel-react,
cmdk, react-hook-form, vaul, input-otp and react-resizable-panels. Run it by hand into an EMPTY folder outside the
repository, never from the engine:

    python scripts/dev/vendor_react_libs/build.py <empty folder> [--tarballs <folder of .tgz>]

1. every package of lock.json (exact versions, each at least two weeks old on the day it was added) is fetched from
   registry.npmjs.org (or read from --tarballs) and refused unless its sha512 matches the lock's integrity; the
   tarballs are opened with tarfile's "data" filter. Nothing is installed and nothing of the packages runs.
2. COPIED: the browser builds a package publishes (UMD), byte for byte.
   BUNDLED: for a package with no browser build, bundle.cjs rewrites its modules with the vendored Babel (ES modules
   to CommonJS, comments dropped but @license, whitespace compacted) into one script that sets a global, then esbuild
   minifies it (names shortened, the /*! banner and the @license comments kept, no syntax newer than the inputs').
   Built twice: two different outputs are refused.
3. EXPORTS: the names each library's global exports, read with Node.js (vm, no network) into exports.json's format.
It prints each file's size and sha256 to compare with VENDOR.md and vendored.py.

esbuild is a BUILD tool only: never shipped, never run by CarlEgid. Its platform package (lock.json's
"@esbuild/linux-x64", the binary inside the tarball; the "esbuild" package and its install script are never used) is
kept outside the repository in ~/.cache/carlegid-vendor-build (CARLEGID_VENDOR_BUILD_CACHE), checked against the
lock's sha512 at every build and unpacked into the work folder.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VENDOR = ROOT / "engine" / "assistant" / "artifacts" / "kinds" / "vendor"
BABEL = VENDOR / "babel.min.js"
BABEL_SHA256 = "a12872ea8da3d29b2a296c51bfac7c482e81419c755f2207a49ad9b77200f4ea"
REACT = "window.React"
REACT_DOM = "window.ReactDOM"
# React's automatic JSX runtime on the classic createElement (React 18's UMD build has no jsx-runtime)
JSX_RUNTIME = ("(function(R){function j(t,p,k){var c={},n;for(n in p)c[n]=p[n];if(k!==undefined)c.key=k;"
               "return R.createElement(t,c);}return{Fragment:R.Fragment,jsx:j,jsxs:j};})(window.React)")

ESBUILD = "@esbuild/linux-x64"
CACHE = Path(os.environ.get("CARLEGID_VENDOR_BUILD_CACHE") or Path.home() / ".cache" / "carlegid-vendor-build")
# what esbuild is asked: minify, keep the legal comments where they are, ASCII output (\u escapes), and ES2022, the
# syntax the inputs already use (date-fns' class fields, three's static blocks): nothing is lowered, so no helper of
# esbuild lands outside the bundle's function (a lower target put "var Za=..." in the page's globals)
MINIFY = ("--minify", "--legal-comments=inline", "--target=es2022", "--log-level=warning")
WRAPPED = re.compile(r"/\*! [^\n]*?\*/\(function\(\)\{")
REACT_EXTERNALS = [("^react$", REACT), ("^react-dom$", REACT_DOM), ("^react/jsx-runtime$", JSX_RUNTIME)]

# file -> (package, path in the package): published browser builds, kept byte for byte
COPIED = {
    "chart-4.6.2.umd.min.js": ("chart.js", "dist/chart.umd.min.js"),
    "framer-motion-14.14.0.min.js": ("framer-motion", "dist/framer-motion.js"),
    "clsx-2.1.1.min.js": ("clsx", "dist/clsx.min.js"),
    "embla-carousel-react-8.6.0.umd.js": ("embla-carousel-react", "embla-carousel-react.umd.js"),
    "react-day-picker-10.0.2.css": ("react-day-picker", "src/style.css"),
    "react-hook-form-7.92.0.umd.js": ("react-hook-form", "dist/index.umd.js"),
}
RADIX = ("@radix-ui/primitive", "@radix-ui/react-compose-refs", "@radix-ui/react-context", "@radix-ui/react-dialog",
         "@radix-ui/react-dismissable-layer", "@radix-ui/react-focus-guards", "@radix-ui/react-focus-scope",
         "@radix-ui/react-id", "@radix-ui/react-portal", "@radix-ui/react-presence", "@radix-ui/react-primitive",
         "@radix-ui/react-slot", "@radix-ui/react-use-callback-ref", "@radix-ui/react-use-controllable-state",
         "@radix-ui/react-use-effect-event", "@radix-ui/react-use-layout-effect", "aria-hidden", "detect-node-es",
         "get-nonce", "react-remove-scroll", "react-remove-scroll-bar", "react-style-singleton", "tslib",
         "use-callback-ref", "use-sidecar")
# file -> recipe: packages, entry, global, externals [(regex, expression)], aliases
BUNDLED = {
    "three-0.187.0.min.js": {"packages": ("three",), "entry": "three/build/three.module.js", "global": "THREE"},
    "three-orbit-controls-0.187.0.min.js": {
        "packages": ("three",), "entry": "three/examples/jsm/controls/OrbitControls.js",
        "global": "ThreeOrbitControls", "externals": [("^three$", "window.THREE")]},
    "tailwind-merge-3.7.3.min.js": {"packages": ("tailwind-merge",), "entry": "tailwind-merge",
                                    "global": "tailwindMerge"},
    "class-variance-authority-0.7.1.min.js": {"packages": ("class-variance-authority",),
                                              "entry": "class-variance-authority", "global": "classVarianceAuthority",
                                              "externals": [("^clsx$", "window.clsx")]},
    "date-fns-4.4.0.min.js": {"packages": ("date-fns",), "entry": "date-fns/index.js", "global": "dateFns"},
    "react-day-picker-10.0.2.min.js": {
        "packages": ("react-day-picker", "date-fns", "@date-fns/tz"), "entry": "react-day-picker",
        "global": "ReactDayPicker",
        "externals": [("^react$", REACT), ("^react/jsx-runtime$", JSX_RUNTIME),
                      ("^date-fns(/[A-Za-z]+)?$", "window.dateFns")]},
    "sonner-2.0.8.min.js": {"packages": ("sonner",), "entry": "sonner", "global": "Sonner",
                            "externals": REACT_EXTERNALS},
    "cmdk-1.1.1.min.js": {"packages": ("cmdk",) + RADIX, "entry": "cmdk", "global": "Cmdk",
                          "externals": REACT_EXTERNALS, "aliases": {"tslib": "tslib/tslib.es6.js"}},
    "vaul-1.1.2.min.js": {"packages": ("vaul",) + RADIX, "entry": "vaul", "global": "Vaul",
                          "externals": REACT_EXTERNALS, "aliases": {"tslib": "tslib/tslib.es6.js"}},
    "input-otp-1.5.0.min.js": {"packages": ("input-otp",), "entry": "input-otp", "global": "InputOTP",
                               "externals": REACT_EXTERNALS},
    "react-resizable-panels-4.27.0.min.js": {"packages": ("react-resizable-panels",),
                                             "entry": "react-resizable-panels", "global": "ReactResizablePanels",
                                             "externals": REACT_EXTERNALS},
}
# library -> (the files it needs in load order, its global): what EXPORTS reads
GLOBALS = {
    "three": (("three-0.187.0.min.js",), "THREE"),
    "three-orbit-controls": (("three-0.187.0.min.js", "three-orbit-controls-0.187.0.min.js"), "ThreeOrbitControls"),
    "chart.js": (("chart-4.6.2.umd.min.js",), "Chart"),
    "framer-motion": (("framer-motion-14.14.0.min.js",), "Motion"),
    "clsx": (("clsx-2.1.1.min.js",), "clsx"),
    "tailwind-merge": (("tailwind-merge-3.7.3.min.js",), "tailwindMerge"),
    "class-variance-authority": (("clsx-2.1.1.min.js", "class-variance-authority-0.7.1.min.js"),
                                 "classVarianceAuthority"),
    "date-fns": (("date-fns-4.4.0.min.js",), "dateFns"),
    "react-day-picker": (("date-fns-4.4.0.min.js", "react-day-picker-10.0.2.min.js"), "ReactDayPicker"),
    "sonner": (("sonner-2.0.8.min.js",), "Sonner"),
    "embla-carousel-react": (("embla-carousel-react-8.6.0.umd.js",), "EmblaCarouselReact"),
    "cmdk": (("cmdk-1.1.1.min.js",), "Cmdk"),
    "react-hook-form": (("react-hook-form-7.92.0.umd.js",), "ReactHookForm"),
    "vaul": (("vaul-1.1.2.min.js",), "Vaul"),
    "input-otp": (("input-otp-1.5.0.min.js",), "InputOTP"),
    "react-resizable-panels": (("react-resizable-panels-4.27.0.min.js",), "ReactResizablePanels"),
}


def checked(name: str, pin: dict, data: bytes) -> bytes:
    algorithm, _, digest = pin["integrity"].partition("-")
    if algorithm != "sha512" or base64.b64encode(hashlib.sha512(data).digest()).decode() != digest:
        sys.exit(f"{name} {pin['version']}: the tarball does not match the lock's integrity")
    return data


def unpack(tarball: Path, target: Path, name: str, pin: dict) -> Path:
    with tarfile.open(tarball) as archive:
        archive.extractall(target, filter="data")
    manifest = json.loads((target / "package" / "package.json").read_text(encoding="utf-8"))
    if manifest.get("version") != pin["version"] or manifest.get("license") != pin["license"]:
        sys.exit(f"{name}: package.json says {manifest.get('version')} {manifest.get('license')}")
    return target / "package"


def fetch(lock: dict, tarballs: Path | None, work: Path) -> dict[str, Path]:
    """{package: its extracted folder}, every tarball checked against the lock's sha512 first (the build tool apart)."""
    folders = {}
    for name, pin in lock.items():
        if pin.get("build_tool"):
            continue
        data = (tarballs / Path(pin["tarball"]).name).read_bytes() if tarballs else \
            urllib.request.urlopen(pin["tarball"], timeout=120).read()
        keep = work / "tarballs" / Path(pin["tarball"]).name
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_bytes(checked(name, pin, data))
        folders[name] = unpack(keep, work / "pkg" / name.replace("/", "__"), name, pin)
    return folders


def esbuild(lock: dict, tarballs: Path | None, work: Path) -> Path:
    """esbuild's binary unpacked into the work folder from its platform tarball, kept in CACHE (downloaded once,
    checked against the lock's sha512 at every build); its install script is never run, there is none to run."""
    if platform.system() != "Linux" or platform.machine().lower() not in ("x86_64", "amd64"):
        sys.exit(f"lock.json pins {ESBUILD} only: add the pin of this platform's @esbuild package first")
    pin = lock[ESBUILD]
    name = Path(pin["tarball"]).name
    cached = CACHE / name
    if not cached.is_file():
        given = tarballs / name if tarballs else None
        data = given.read_bytes() if given and given.is_file() else \
            urllib.request.urlopen(pin["tarball"], timeout=300).read()
        CACHE.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(checked(ESBUILD, pin, data))
    checked(ESBUILD, pin, cached.read_bytes())
    binary = unpack(cached, work / "tools" / "esbuild", ESBUILD, pin) / "bin" / "esbuild"
    binary.chmod(0o755)
    version = subprocess.run([str(binary), "--version"], check=True, capture_output=True, text=True).stdout.strip()
    if version != pin["version"]:
        sys.exit(f"esbuild says {version}, lock.json pins {pin['version']}")
    return binary


def bundle(name: str, recipe: dict, folders: dict[str, Path], lock: dict, out: Path, work: Path,
           minifier: Path) -> None:
    used = ", ".join(f"{package} {lock[package]['version']} ({lock[package]['license']})"
                     for package in recipe["packages"])
    spec = {"packages": {package: str(folders[package]) for package in recipe["packages"]},
            "entry": recipe["entry"], "global": recipe["global"],
            "externals": [list(pair) for pair in recipe.get("externals", ())], "aliases": recipe.get("aliases", {}),
            "banner": f"{name}: {used}; bundled for CarlEgid by scripts/dev/vendor_react_libs from the npm tarballs, "
                      f"minified by esbuild {lock[ESBUILD]['version']}"}
    spec_file = work / f"{name}.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    raw = work / "raw" / name
    raw.parent.mkdir(exist_ok=True)
    subprocess.run(["node", str(HERE / "bundle.cjs"), str(BABEL), str(spec_file), str(raw)], check=True, cwd=work)
    subprocess.run([str(minifier), str(raw), *MINIFY, f"--outfile={out / name}"], check=True, cwd=work)
    text = (out / name).read_text(encoding="utf-8")
    if not WRAPPED.match(text) or not text.endswith("})();\n"):
        sys.exit(f"{name}: the minified file is not the banner and one function (a global would leak)")


def build(folders: dict[str, Path], lock: dict, out: Path, work: Path, minifier: Path) -> None:
    out.mkdir(parents=True)
    for name, (package, inner) in COPIED.items():
        shutil.copyfile(folders[package] / inner, out / name)
    for name, recipe in BUNDLED.items():
        bundle(name, recipe, folders, lock, out, work, minifier)


def exports(out: Path) -> dict[str, list[str]]:
    script = HERE / "exports.cjs"
    plan = {library: {"files": [str(out / name) for name in files], "global": global_name}
            for library, (files, global_name) in GLOBALS.items()}
    react = [str(VENDOR / "react.production.min.js"), str(VENDOR / "react-dom.production.min.js")]
    found = subprocess.run(["node", str(script), json.dumps({"react": react, "libraries": plan})], check=True,
                           capture_output=True, text=True).stdout
    return json.loads(found)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("work", type=Path, help="an empty folder outside the repository")
    parser.add_argument("--tarballs", type=Path, help="a folder with the .tgz files already downloaded")
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        sys.exit(f"{work} is not empty")
    if hashlib.sha256(BABEL.read_bytes()).hexdigest() != BABEL_SHA256:
        sys.exit("the vendored Babel does not match its pinned sha256")
    lock = json.loads((HERE / "lock.json").read_text(encoding="utf-8"))
    folders = fetch(lock, args.tarballs, work)
    minifier = esbuild(lock, args.tarballs, work)
    build(folders, lock, work / "dist", work, minifier)
    build(folders, lock, work / "again", work, minifier)
    for path in sorted((work / "dist").iterdir()):
        data, again = path.read_bytes(), (work / "again" / path.name).read_bytes()
        if data != again:
            sys.exit(f"two builds of {path.name} differ")
        print(f"{path.name}  {len(data):,} bytes  gzip {len(gzip.compress(data, 9, mtime=0)):,}  "
              f"sha256 {hashlib.sha256(data).hexdigest()}")
    (work / "exports.json").write_text(json.dumps(exports(work / "dist"), separators=(",", ":")), encoding="utf-8")
    print(f"exports: {work / 'exports.json'}")


if __name__ == "__main__":
    main()
