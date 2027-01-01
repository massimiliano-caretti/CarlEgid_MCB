"""The vendored libraries of the react and mermaid kinds: present, pinned (sha256), licensed, listed in VENDOR.md."""

from __future__ import annotations

import hashlib

import pytest

from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.store import MAX_TEXT_FILE_BYTES

LICENSES = {"react": "LICENSE-react", "react-dom": "LICENSE-react-dom", "babel": "LICENSE-babel-standalone",
            "mermaid": "LICENSE-mermaid", "react-is": "LICENSE-react-is", "lucide-react": "LICENSE-lucide-react",
            "recharts": "LICENSE-recharts", "lodash": "LICENSE-lodash", "papaparse": "LICENSE-papaparse",
            "xlsx": "LICENSE-xlsx", "d3": "LICENSE-d3", "mathjs": "LICENSE-mathjs", "marked": "LICENSE-marked",
            "dompurify": "LICENSE-dompurify", "katex": "LICENSE-katex", "codemirror": "LICENSE-codemirror",
            # 2026-12-16 (VENDOR.md "AP-5")
            "three": "LICENSE-three", "three-orbit-controls": "LICENSE-three", "chart.js": "LICENSE-chart.js",
            "framer-motion": "LICENSE-framer-motion", "clsx": "LICENSE-clsx", "tailwind-merge": "LICENSE-tailwind-merge",
            "class-variance-authority": "LICENSE-class-variance-authority", "date-fns": "LICENSE-date-fns",
            "react-day-picker": "LICENSE-react-day-picker", "react-day-picker-css": "LICENSE-react-day-picker",
            "sonner": "LICENSE-sonner", "embla-carousel-react": "LICENSE-embla-carousel-react", "cmdk": "LICENSE-cmdk",
            "react-hook-form": "LICENSE-react-hook-form", "vaul": "LICENSE-vaul", "input-otp": "LICENSE-input-otp",
            "react-resizable-panels": "LICENSE-react-resizable-panels"}
# the license each one is published under, and words of its text
LICENSE_TEXT = {"MIT": ("Permission is hereby granted",), "ISC": ("ISC", "Permission to use, copy, modify"),
                "Apache-2.0": ("Apache License", "Version 2.0")}
KIND_OF_LICENSE = {"lucide-react": "ISC", "d3": "ISC", "xlsx": "Apache-2.0", "mathjs": "Apache-2.0",
                   "dompurify": "Apache-2.0", "class-variance-authority": "Apache-2.0"}
NOTICES = {"NOTICE-recharts-bundled.txt", "NOTICE-mathjs-bundled.txt", "NOTICE-codemirror-bundled.txt",
           "NOTICE-cmdk-bundled.txt", "NOTICE-react-day-picker-bundled.txt", "NOTICE-vaul-bundled.txt"}


@pytest.mark.parametrize("name", sorted(vendored.FILES))
def test_every_library_is_present_pinned_and_licensed(name):
    filename = vendored.FILES[name]
    data = (vendored.VENDOR / filename).read_bytes()
    assert hashlib.sha256(data).hexdigest() == vendored.SHA256[filename] and vendored.data(name) == data
    assert len(data) < MAX_TEXT_FILE_BYTES
    license_text = (vendored.VENDOR / LICENSES[name]).read_text(encoding="utf-8")
    assert all(words in license_text for words in LICENSE_TEXT[KIND_OF_LICENSE.get(name, "MIT")])
    listing = (vendored.VENDOR / "VENDOR.md").read_text(encoding="utf-8")
    assert vendored.SHA256[filename] in listing and filename in listing and LICENSES[name] in listing


def test_the_vendor_folder_holds_only_what_is_listed_and_stays_small():
    expected = set(vendored.FILES.values()) | set(LICENSES.values()) | NOTICES | {"VENDOR.md", "exports.json",
                                                                                   vendored.KATEX_DIR}
    assert {path.name for path in vendored.VENDOR.iterdir()} == expected
    # React, Babel, Mermaid and the React libraries; a version ships only what its page loads
    assert sum(path.stat().st_size for path in vendored.VENDOR.iterdir()) < 15 * 1024 * 1024


def test_a_changed_library_is_refused(monkeypatch, tmp_path):
    (tmp_path / "react.production.min.js").write_bytes(b"tampered")
    monkeypatch.setattr(vendored, "VENDOR", tmp_path)
    vendored.blob.cache_clear()
    try:
        with pytest.raises(ValueError, match="sha256"):
            vendored.data("react")
    finally:
        vendored.blob.cache_clear()


def test_katex_style_and_fonts_are_pinned_licensed_and_listed():
    files = vendored.katex_files()
    assert len(files) == 20 and all(path.startswith("_vendor/katex-0.16.11/fonts/") for path in files)
    listing = (vendored.VENDOR / "VENDOR.md").read_text(encoding="utf-8")
    for path, data in {**files, vendored.PREFIX + vendored.KATEX_STYLE: vendored.blob(vendored.KATEX_STYLE)}.items():
        filename = path.removeprefix(vendored.PREFIX)
        assert hashlib.sha256(data).hexdigest() == vendored.SHA256[filename] and vendored.SHA256[filename] in listing
    style = vendored.katex_style()
    assert all(f"url(_vendor/{font})" in style for font in vendored.KATEX_FONTS) and "url(fonts/" not in style
    fonts = vendored.VENDOR / vendored.KATEX_DIR / "fonts"
    assert {path.name for path in fonts.iterdir()} == {font.rsplit("/", 1)[1] for font in vendored.KATEX_FONTS} | {"OFL.txt"}
    assert "SIL OPEN FONT LICENSE" in (fonts / "OFL.txt").read_text(encoding="utf-8").upper()


def test_files_tags_and_inlining():
    files = vendored.files("react", "react-dom")
    assert list(files) == ["_vendor/react.production.min.js", "_vendor/react-dom.production.min.js"]
    tags = vendored.script_tags("react", "react-dom")
    assert tags.index("react.production") < tags.index("react-dom.production")
    page = f"<body>{tags}</body>"
    inlined = vendored.inline(page, "react", "react-dom")
    assert "src=\"_vendor/" not in inlined and inlined.count("<script>/**") == 2 and "@license React" in inlined
    assert vendored.is_vendored("_vendor/x.js") and not vendored.is_vendored("App.jsx")


def test_the_bundled_libraries_name_their_packages_and_the_lock_pins_every_one():
    """The files bundled by scripts/dev/vendor_react_libs carry a banner naming each package and version they hold and
    the esbuild that minified them; lock.json pins every package with its sha512 integrity and a license among the
    accepted ones, esbuild's platform package marked as a build tool (no file of the vendor folder comes from it)."""
    import json
    from pathlib import Path
    lock = json.loads((Path(__file__).resolve().parents[5] / "scripts" / "dev" / "vendor_react_libs" / "lock.json")
                      .read_text(encoding="utf-8"))
    assert {pin["license"] for pin in lock.values()} <= {"MIT", "Apache-2.0", "ISC", "0BSD"}
    assert all(pin["integrity"].startswith("sha512-") and pin["tarball"].startswith("https://registry.npmjs.org/")
               for pin in lock.values())
    tools = {name for name, pin in lock.items() if pin.get("build_tool")}
    assert tools == {"@esbuild/linux-x64"}
    minifier = f"minified by esbuild {lock['@esbuild/linux-x64']['version']} "
    for name in ("three", "three-orbit-controls", "tailwind-merge", "class-variance-authority", "date-fns",
                 "react-day-picker", "sonner", "cmdk", "vaul", "input-otp", "react-resizable-panels"):
        package = "three" if name == "three-orbit-controls" else name
        assert vendored.FILES[name].endswith(".min.js")
        text = vendored.data(name).decode("utf-8")
        assert text.startswith(f"/*! {vendored.FILES[name]}: {package} {lock[package]['version']} (")
        banner, _, code = text.partition("*/")
        assert banner.endswith(minifier) and "\n" not in banner
        assert code.startswith("(function(){") and code.endswith("})();\n")      # no global but the library's
    for notice_file in ("NOTICE-cmdk-bundled.txt", "NOTICE-vaul-bundled.txt"):
        notice = (vendored.VENDOR / notice_file).read_text(encoding="utf-8")
        assert all(f"{name} {pin['version']}" in notice for name, pin in lock.items()
                   if name.startswith("@radix-ui/") or name in ("tslib", "aria-hidden", "react-remove-scroll"))
