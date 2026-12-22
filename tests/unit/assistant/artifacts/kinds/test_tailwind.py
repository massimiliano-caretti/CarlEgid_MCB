"""Tailwind-style utilities written at publish (kinds/tailwind.py): class names -> rules, variants, the preflight
only for a component that really uses them, and the react page that carries them."""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds import react, react_compile, tailwind


@pytest.mark.parametrize(("name", "css"), [
    ("p-4", ".p-4 { padding: 1rem; }"),
    ("px-2.5", r".px-2\.5 { padding-left: 0.625rem; padding-right: 0.625rem; }"),
    ("-mt-2", ".-mt-2 { margin-top: calc(0.5rem * -1); }"),
    ("w-1/2", r".w-1\/2 { width: 50%; }"),
    ("w-[calc(100%-2rem)]", r".w-\[calc\(100\%-2rem\)\] { width: calc(100% - 2rem); }"),
    ("max-w-md", ".max-w-md { max-width: 28rem; }"),
    ("min-h-screen", ".min-h-screen { min-height: 100vh; }"),
    ("flex", ".flex { display: flex; }"),
    ("items-center", ".items-center { align-items: center; }"),
    ("justify-between", ".justify-between { justify-content: space-between; }"),
    ("grid-cols-3", ".grid-cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }"),
    ("text-2xl", ".text-2xl { font-size: 1.5rem; line-height: 2rem; }"),
    ("font-semibold", ".font-semibold { font-weight: 600; }"),
    ("text-gray-700", ".text-gray-700 { color: #374151; }"),
    ("bg-blue-500/50", r".bg-blue-500\/50 { background-color: color-mix(in srgb, #3b82f6 50%, transparent); }"),
    ("bg-[#ff0000]", r".bg-\[\#ff0000\] { background-color: #ff0000; }"),
    ("border", ".border { border-width: 1px; }"),
    ("border-gray-200", ".border-gray-200 { border-color: #e5e7eb; }"),
    ("rounded-lg", ".rounded-lg { border-radius: .5rem; }"),
    ("opacity-50", ".opacity-50 { opacity: 0.5; }"),
    ("space-y-4", ".space-y-4 > :not([hidden]) ~ :not([hidden]) { margin-top: 1rem; }"),
    ("!p-0", r".\!p-0 { padding: 0px !important; }"),
    ("hover:bg-gray-50", r".hover\:bg-gray-50:hover { background-color: #f9fafb; }"),
    ("group-hover:text-white", r".group:hover .group-hover\:text-white { color: #ffffff; }"),
    ("md:grid-cols-2", r"@media (min-width: 768px) { .md\:grid-cols-2 { grid-template-columns: repeat(2, "
                       r"minmax(0, 1fr)); } }"),
    ("2xl:p-8", r"@media (min-width: 1536px) { .\32 xl\:p-8 { padding: 2rem; } }"),
    ("dark:bg-gray-900", r"@media (prefers-color-scheme: dark) { .dark\:bg-gray-900 { background-color: #111827; } }"),
])
def test_a_class_name_becomes_its_rule(name, css):
    found = tailwind.rule_for(name)
    assert found is not None and found[1].strip() == css


@pytest.mark.parametrize("name", ["card", "foo-bar", "p-x", "hover:card", "weird:p-4", "bg-nocolor-500",
                                  "w-[url(x)]", "text-[red;}]"])
def test_unknown_or_unsafe_names_are_ignored(name):
    assert tailwind.rule_for(name) is None


def test_class_names_come_from_every_literal_and_template():
    code = 'const c = clsx("p-2", on && \'bg-white\');\n<div className={`flex ${on ? "gap-2 text-sm" : "gap-4"}`}/>'
    assert tailwind.class_names(code) == ["p-2", "bg-white", "flex", "gap-2", "text-sm", "gap-4"]


def test_later_utilities_and_larger_screens_win():
    css = tailwind.stylesheet('<div className="md:p-8 px-2 p-4 sm:p-6 flex"/>')
    assert css.index(".p-4 ") < css.index(".px-2 ") < css.index(r".sm\:p-6") < css.index(r".md\:p-8")
    assert css.startswith(tailwind.PREFLIGHT) and tailwind.THEMED_BODY in css and tailwind.LIGHT_ONLY not in css


def test_only_a_page_with_its_own_colours_is_kept_light():
    layout = tailwind.stylesheet('<div className="p-4 flex gap-2 rounded-xl text-sm font-medium"/>')
    coloured = tailwind.stylesheet('<div className="p-4 flex gap-2 bg-white text-gray-900"/>')
    arbitrary = tailwind.stylesheet('<div className="p-4 flex gap-2 border-[#ddd]"/>')
    with_dark = tailwind.stylesheet('<div className="p-4 flex bg-white dark:bg-gray-900"/>')
    assert tailwind.THEMED_BODY in layout and tailwind.LIGHT_ONLY not in layout       # follows the viewer's theme
    assert tailwind.LIGHT_ONLY in coloured and tailwind.THEMED_BODY not in coloured   # chosen for a light page
    assert tailwind.DARK_BODY in with_dark
    assert tailwind.LIGHT_ONLY in arbitrary or tailwind.stylesheet('<div className="p-4 flex"/>') == ""


def test_a_component_without_utilities_keeps_the_carlegid_look(monkeypatch):
    monkeypatch.setenv(react_compile.NODE_ENV, "off")
    plain = 'export default function App() { return <div className="card">hi</div>; }'
    assert tailwind.stylesheet(plain) == ""
    assert "button:hover { border-color: var(--accent); }" in react.render_page({"App.jsx": plain})
    styled = 'export default function App() { return <div className="flex gap-2 p-4 animate-spin">hi</div>; }'
    html = react.render_page({"App.jsx": styled})
    assert ".gap-2 { gap: 0.5rem; }" in html and "@keyframes spin" in html
    assert "button:hover { border-color: var(--accent); }" not in html          # the preflight instead
