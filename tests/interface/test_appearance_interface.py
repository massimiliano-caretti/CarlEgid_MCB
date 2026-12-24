"""
UNS-20: the look of the interface (interface/js/state/appearance.js, components/appearance_*.js, settings_search.js,
css/appearance*.css) in node with the fake DOM and engine client of test_artifacts_interface.py:

  - start-up pays only for reading the saved choice: the editor, the sync, the search and their translations and
    stylesheets are not in the index's graph or catalog; the few lines in <head> come before every stylesheet;
  - those lines and attributesOf give the same attributes for every choice and system setting;
  - a change applies at once (no reload), the extra stylesheet only when a choice needs it;
  - the engine's copy and the browser's: the newer wins, another user's look never stays, a change is sent once;
  - the search of Settings keeps the matching sections and settings (with their sub-heading), Esc gives all back;
  - the editor's groups save the choices; the first start's step is skippable and marks itself seen;
  - every accent and the high-contrast palette meet their WCAG ratios.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
INDEX = (INTERFACE / "index.html").read_text(encoding="utf-8")
LAZY = ("appearance_editor", "appearance_sync", "appearance_choices", "appearance_picture", "settings_search")


def module_graph():
    spec = importlib.util.spec_from_file_location("serve_interface", INTERFACE / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server.module_graph(INTERFACE, "js/main.js")


def boot_script() -> str:
    head = INDEX[:INDEX.index("</head>")]
    return re.search(r"<script>(.*?)</script>", head, re.S).group(1)


def test_start_up_reads_the_saved_choice_and_nothing_more():
    graph = module_graph()
    assert "js/state/appearance.js" in graph and not [name for name in graph if any(lazy in name for lazy in LAZY)]
    head = INDEX[:INDEX.index("</head>")]
    assert head.index("<script>") < head.index('rel="stylesheet"')          # before the first paint's stylesheets
    assert "appearance.css" not in re.findall(r'<link rel="stylesheet" href="([^"]+)"', INDEX)
    start_up = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((INTERFACE / "i18n" / "pages" / "appearance" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and "Appearance" in start_up and "Search the settings" in start_up
    settings = (INTERFACE / "js" / "components" / "interface_settings.js").read_text(encoding="utf-8")
    assert 'import("./appearance_editor.js")' in settings and 'import("./settings_search.js")' in settings
    assert "from \"./appearance_" not in settings and "from \"./settings_search" not in settings
    general = (INTERFACE / "js" / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert '["system", t("Same as the system")], ["dark", t("Dark")], ["light", t("Light")]' in general   # kept
    menu = (INTERFACE / "js" / "components" / "user_menu.js").read_text(encoding="utf-8")
    assert 'label: t("Theme"), control: themeControl()' in menu and 'label: t("Appearance")' in menu


BOOT_AND_RULES = r"""
const rules = await import("__JS__/state/appearance.js");
const BOOT = __BOOT__;
const cases = [
  [{}, []], [{ theme: "light" }, ["(prefers-color-scheme: dark)"]], [{ theme: "system" }, ["(prefers-color-scheme: light)"]],
  [{ theme: "dark", contrast: "more", accent: "ocean" }, []], [{ contrast: "system" }, ["(prefers-contrast: more)"]],
  [{ contrast: "standard" }, ["(prefers-contrast: more)"]], [{ font: "book", textSize: "large" }, []],
  [{ motion: "system" }, ["(prefers-reduced-motion: reduce)"]], [{ motion: "reduce" }, []],
  [{ wallpaper: "dunes", wallpaperStrength: "vivid" }, []], [{ wallpaper: "none", wallpaperStrength: "vivid" }, []],
  [{ wallpaper: "picture" }, []], [{ accent: "terracotta", font: "system", textSize: "normal" }, []],
  [{ frame: "none" }, []], [{ frame: "porthole" }, []], [{ frame: "odd" }, []],
];
const out = [];
for (const [prefs, media] of cases) {
  const attrs = {}; const head = []; const style = {};
  globalThis.localStorage = { getItem: () => JSON.stringify(prefs), setItem() {} };
  globalThis.window.matchMedia = (q) => ({ matches: media.includes(q) });
  const root = { setAttribute: (n, v) => { attrs[n] = v; }, style };
  const doc = { documentElement: root, head: { appendChild: (n) => head.push(n) }, createElement: () => ({ setAttribute(n, v) { this[n] = v; } }) };
  new Function("document", "localStorage", "window", "matchMedia", BOOT)(doc, globalThis.localStorage, globalThis.window, globalThis.window.matchMedia);
  const expected = Object.fromEntries(Object.entries(rules.attributesOf(prefs, (q) => media.includes(q))).filter(([, v]) => v !== null));
  out.push({ same: JSON.stringify(Object.entries(attrs).sort()) === JSON.stringify(Object.entries(expected).sort()),
    linked: head.length === 1 && head[0].href === "css/appearance.css" && head[0].blocking === "render",
    needs: rules.needsStyle(rules.attributesOf(prefs, (q) => media.includes(q))), scheme: style.colorScheme, attrs, expected });
}
console.log(JSON.stringify(out));
"""


@needs_node
def test_the_lines_in_head_and_the_module_give_the_same_look():
    out = run_node(BOOT_AND_RULES.replace("__BOOT__", json.dumps(boot_script())))
    assert all(case["same"] for case in out), [case for case in out if not case["same"]]
    assert [case["linked"] for case in out] == [case["needs"] for case in out]
    assert [case["needs"] for case in out] == [False, False, False, True, True, False, True, True, True, True, False, True, False,
                                               False, False, False]
    assert out[1]["attrs"]["data-scheme"] == "light" and out[2]["scheme"] == "light"
    assert out[9]["attrs"]["data-wallpaper-strength"] == "vivid" and "data-wallpaper" not in out[10]["attrs"]
    # the porthole is off by default (owner, 2026-12-23): only turning it on sets data-frame (its rules are in shell.css)
    assert "data-frame" not in out[13]["attrs"] and out[14]["attrs"].get("data-frame") == "porthole"
    assert "data-frame" not in out[15]["attrs"]


def test_the_porthole_frame_hangs_from_the_top_bar_and_its_drawing_matches_the_css():
    """The owner, 2026-12-10: the space station's window frames the work area on the left and top (computer widths),
    drawn by scripts/dev/render_porthole.py; on only with data-frame="porthole" (Settings > Appearance; off by default since 2026-12-23)."""
    topbar = INDEX[INDEX.index('<header class="topbar">'):INDEX.index("</header>", INDEX.index('<header class="topbar">'))]
    assert 'class="porthole" aria-hidden="true"' in topbar
    shell = (INTERFACE / "css" / "shell.css").read_text(encoding="utf-8")
    assert "frame-wave" not in shell                                   # the wave it replaced is gone
    assert ':root[data-frame="porthole"] .porthole' in shell and "pointer-events: none" in shell
    script = (INTERFACE.parent / "scripts" / "dev" / "render_porthole.py").read_text(encoding="utf-8")
    sizes = {name: int(re.search(rf"^{name} = (\d+)", script, re.M).group(1)) for name in ("B", "RI", "TILE")}
    assert f"--porthole-band: {sizes['B']}px" in shell and f"--porthole-radius: {sizes['RI']}px" in shell
    assert f"--porthole-corner: {sizes['B'] + sizes['RI']}px" in shell and f"--porthole-tile: {sizes['TILE']}px" in shell
    from PIL import Image
    folder = INTERFACE / "assets" / "porthole"
    assert Image.open(folder / "top.png").size == (2 * sizes["TILE"], 2 * sizes["B"])
    assert Image.open(folder / "left.png").size == (2 * sizes["B"], 2 * sizes["TILE"])
    assert Image.open(folder / "corner.png").size == (2 * (sizes["B"] + sizes["RI"]),) * 2


@needs_node
def test_a_change_applies_at_once_and_links_the_extra_style_only_when_needed():
    out = run_node(r"""
const attrs = {}; const head = []; const code = { href: "vendor/hljs-dark.min.css?v=1" };
const root = { setAttribute: (n, v) => { attrs[n] = v; }, removeAttribute: (n) => { delete attrs[n]; }, getAttribute: (n) => attrs[n] ?? null,
  style: { setProperty(n, v) { this[n] = v; }, removeProperty(n) { delete this[n]; } } };
document.documentElement = root;
document.head = { append: (n) => { head.push(n); setTimeout(() => n.dispatch("load"), 0); } };
byId["hljs-theme"] = code;
const _get = document.getElementById; document.getElementById = (id) => (id === "appearance-style" ? head.find((n) => n.id === id) || null : _get(id));
const { appState } = await import("__JS__/state/app_state.js");
const look = await import("__JS__/state/appearance.js");
look.startAppearance();
const plain = { ...attrs, links: head.length };
appState.setPreference("theme", "light");
const light = { ...attrs, links: head.length, code: code.href };
appState.setPreference("accent", "forest"); await tick(); await tick();
const accent = { ...attrs, links: head.length, href: head[0]?.href };
appState.setPreference("accent", "terracotta"); appState.setPreference("wallpaper", "picture");
look.setWallpaperPicture('blob:x"y'); await tick();
console.log(JSON.stringify({ plain, light, accent, after: { ...attrs }, links: head.length, picture: root.style["--wallpaper-picture"],
  of: look.appearanceOf({ theme: "neon", accent: "ocean", textSize: 4 }) }));
""")
    assert out["plain"] == {"data-scheme": "dark", "links": 0}
    assert out["light"]["data-theme"] == "light" and out["light"]["links"] == 0 and "hljs-light" in out["light"]["code"]
    assert out["accent"]["data-accent"] == "forest" and out["accent"]["links"] == 1 and out["accent"]["href"] == "css/appearance.css"
    assert "data-accent" not in out["after"] and out["after"]["data-wallpaper"] == "picture" and out["links"] == 1
    assert out["picture"] == 'url("blob:xy")'
    assert out["of"]["theme"] == "system" and out["of"]["accent"] == "ocean" and out["of"]["textSize"] == "normal"


SYNC = r"""
document.head = { append: (n) => { (n.listeners?.load || []).forEach((h) => h()); } };
const { appState } = await import("__JS__/state/app_state.js");
const sync = await import("__JS__/components/appearance_sync.js");
const prefs = (extra) => ({ theme: "system", ...extra });
"""


@needs_node
def test_the_newer_copy_wins_and_a_change_is_sent_once():
    out = run_node(SYNC + r"""
const w = sync.winner;
const engineCopy = { appearance: { theme: "dark", accent: "rose" }, updated_at: "2026-11-24T10:00:00+00:00" };
const decisions = {
  nothingKept: w({ appearance: null, updated_at: null }, prefs({ theme: "light" }), "u1"),
  same: w({ appearance: { theme: "light" }, updated_at: "x" }, prefs({ theme: "light" }), "u1"),
  engineNewer: w(engineCopy, prefs({ theme: "light", appearanceSavedAt: "2026-11-24T09:00:00Z", appearanceUser: "u1" }), "u1"),
  browserNewer: w(engineCopy, prefs({ theme: "light", appearanceSavedAt: "2026-11-24T11:00:00Z", appearanceUser: "u1" }), "u1"),
  anotherUser: w(engineCopy, prefs({ theme: "light", appearanceSavedAt: "2026-11-24T11:00:00Z", appearanceUser: "u2" }), "u1"),
  neverStamped: w(engineCopy, prefs({ theme: "light" }), "u1"),
};
appState.set({ user: { id: "u1" }, conversations: [{ id: "c1" }] });
appState.setPreference("theme", "light");
const client = fakeClient({ "/api/appearance": (path, options) => (options.method === "PUT"
  ? { appearance: options.body.appearance, updated_at: "2026-11-24T12:00:00+00:00", welcomed: false, picture: null, can_save: true }
  : { ...engineCopy, welcomed: false, picture: null, can_save: true }) });
await sync.startSync(client);
const adopted = { theme: appState.get("preferences").theme, accent: appState.get("preferences").accent, calls: client.calls.length };
appState.setPreference("font", "book"); appState.setPreference("font", "legible"); appState.setPreference("textSize", "large");
await new Promise((resolve) => setTimeout(resolve, 700));
const puts = client.calls.filter((c) => c.method === "PUT");
console.log(JSON.stringify({ decisions, adopted, puts: puts.map((c) => c.body), keys: Object.keys(puts[0]?.body?.appearance || {}) }));
""")
    assert out["decisions"] == {"nothingKept": "browser", "same": "same", "engineNewer": "engine", "browserNewer": "browser",
                                "anotherUser": "engine", "neverStamped": "engine"}
    assert out["adopted"] == {"theme": "dark", "accent": "rose", "calls": 1}           # adopted: nothing sent back
    assert len(out["puts"]) == 1 and out["puts"][0]["appearance"]["font"] == "legible"   # three changes, one save
    assert out["puts"][0]["appearance"]["textSize"] == "large" and len(out["keys"]) == 11   # with the porthole frame and the status words


@needs_node
def test_a_browser_look_the_engine_never_had_is_sent_and_the_welcome_waits_for_a_first_start():
    out = run_node(SYNC + r"""
appState.set({ user: null, conversations: [] });
appState.setPreference("accent", "ocean");
const client = fakeClient({ "/api/appearance": (path, options) => (options.method === "PUT"
  ? { appearance: options.body.appearance, updated_at: "2026-11-24T12:00:00+00:00", welcomed: Boolean(options.body.welcomed), picture: null, can_save: true }
  : { appearance: null, updated_at: null, welcomed: false, picture: null, can_save: true }) });
await sync.startSync(client, { welcome: true });
await new Promise((resolve) => setTimeout(resolve, 50));
const sent = client.calls.filter((c) => c.method === "PUT").map((c) => c.body);
const dialogs = layer.children.length;
const title = layer.children[0]?.textContent || "";
console.log(JSON.stringify({ sent, dialogs, step: title.includes("Make CarlEgid yours"), stamp: Boolean(appState.get("preferences").appearanceSavedAt),
  owner: appState.get("preferences").appearanceUser }));
""")
    assert out["sent"][0]["appearance"]["accent"] == "ocean"
    assert out["dialogs"] == 1 and out["step"] and out["stamp"] and out["owner"] == "guest"


SETTINGS_BODY = r"""
const search = await import("__JS__/components/settings_search.js");
const node = (tag, text, cls = "") => { const n = new FakeNode(tag); n.className = cls; if (text) n.textContent = text; return n; };
const body = node("div", "", "dialog-body");
const theme = node("label", "Theme", "form-field"); const select = node("select"); select.append(node("option", "Light"), node("option", "Dark"));
theme.append(select);
body.append(node("h3", "General"), theme, node("label", "Reading voice"), node("h3", "Interface"), node("h4", "Keyboard shortcuts"),
  node("p", "Click a shortcut"), node("h4", "Status line"), node("label", "Model"), node("label", "Context"),
  node("h3", "Backups"), node("p", "Copies of the database"));
const visible = () => body.children.filter((n) => !n.className.split(" ").includes("settings-filter-out")).map((n) => n.textContent.slice(0, 18));
"""


@needs_node
def test_the_search_keeps_the_matching_sections_and_settings():
    out = run_node(SETTINGS_BODY + r"""
const found = {};
search.filterSettings(body, "dark"); found.option = visible();
search.filterSettings(body, "status"); found.subheading = visible();
search.filterSettings(body, "backups"); found.section = visible();
search.filterSettings(body, "perché"); found.none = visible();
search.filterSettings(body, "context"); found.context = visible();
search.filterSettings(body, ""); found.all = visible().length;
const input = new FakeNode("input"); input.value = "voice";
await search.attachSettingsSearch(input, body);
const status = body.children[0].textContent;
input.value = "zzz"; await input.dispatch("input");
const none = body.children[0].textContent;
let stopped = false;
await input.dispatch("keydown", { key: "Escape", stopImmediatePropagation: () => { stopped = true; } });
console.log(JSON.stringify({ found, status, none, cleared: input.value, stopped, back: visible().length,
  words: search.queryWords("  Perché  Tema "), accents: search.matchesAll("Perché il tema", ["perche"]) }));
""")
    found = out["found"]
    assert found["option"] == ["General", "ThemeLightDark"]                            # an option of a list finds its setting
    assert found["subheading"] == ["Interface", "Status line", "Model", "Context"]  # the sub-heading keeps its settings
    assert found["section"] == ["Backups", "Copies of the data"]
    assert found["none"] == [] and found["context"] == ["Interface", "Status line", "Context"]
    assert found["all"] == 11
    assert out["status"].startswith("1 matching") and "zzz" in out["none"]
    assert out["cleared"] == "" and out["stopped"] and out["back"] == 12          # every section back (+ the status line)
    assert out["words"] == ["perche", "tema"] and out["accents"]


EDITOR = r"""
globalThis.requestAnimationFrame = (f) => setTimeout(f, 0);
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
document.documentElement = { getAttribute: () => "dark", setAttribute() {}, removeAttribute() {}, style: { setProperty() {}, removeProperty() {} } };
const sheets = [];
document.head = { append: (n) => { sheets.push(n.attrs?.href || n.href); n.dispatch?.("load"); (n.listeners?.load || []).forEach((h) => h()); } };
const { appState } = await import("__JS__/state/app_state.js");
const look = await import("__JS__/state/appearance.js");
const client = fakeClient({ "/api/appearance": (path, options) => ({ appearance: options.body?.appearance || null,
  updated_at: "2026-11-24T12:00:00+00:00", welcomed: Boolean(options.body?.welcomed), picture: null, can_save: true }) });
look.afterStartAppearance(client);
const editor = await import("__JS__/components/appearance_editor.js");
appState.set({ conversations: [] });
const radios = (root, key) => walk(root).filter((n) => n.tagName === "fieldset" && n.attrs["data-key"] === key)
  .flatMap((g) => walk(g).filter((n) => n.tagName === "input" && n.attrs.type === "radio"));
"""


@needs_node
def test_the_editor_saves_each_choice_and_the_step_is_skippable():
    out = run_node(EDITOR + r"""
const box = new FakeNode("details");
await editor.renderAppearanceEditor(box);
const groups = walk(box).filter((n) => n.tagName === "fieldset").map((n) => n.attrs["data-key"]);
const accent = radios(box, "accent").find((n) => n.value === "violet"); accent.checked = true; await accent.dispatch("change");
const wall = radios(box, "wallpaper").find((n) => n.value === "aurora"); wall.checked = true; await wall.dispatch("change");
const picked = { accent: appState.get("preferences").accent, wallpaper: appState.get("preferences").wallpaper };
await buttonsNamed(box, "Back to the usual look")[0].click();
const reset = { accent: appState.get("preferences").accent, wallpaper: appState.get("preferences").wallpaper };
await editor.openAppearanceStep();
const step = layer.children[layer.children.length - 1];
const compact = walk(step).filter((n) => n.tagName === "fieldset").map((n) => n.attrs["data-key"]);
await buttonsNamed(step, "Not now")[0].click(); await tick();
console.log(JSON.stringify({ groups, picked, reset, compact, open: layer.children.length, welcomed: appState.get("preferences").appearanceWelcomed,
  sent: client.calls.filter((c) => c.method === "PUT" && c.body.welcomed).length, sheets,
  families: editor.familiesOf('"Atkinson Hyperlegible", Lexend, Verdana, sans-serif, var(--x)'),
  installed: editor.firstInstalled(["Nope"]), chooser: buttonsNamed(box, "Choose a picture…").length }));
""")
    assert out["groups"] == ["theme", "contrast", "accent", "font", "textSize", "wallpaper", "wallpaperStrength", "earthTime"]
    assert out["picked"] == {"accent": "violet", "wallpaper": "aurora"}
    assert out["reset"] == {"accent": "terracotta", "wallpaper": "none"}
    assert out["compact"] == ["theme", "accent", "wallpaper", "wallpaperStrength", "earthTime"]
    assert out["open"] == 0 and out["welcomed"] is True and out["sent"] == 1
    assert "css/appearance_editor.css" in out["sheets"] and "css/appearance.css" in out["sheets"]
    assert out["families"] == ["Atkinson Hyperlegible", "Lexend", "Verdana"] and out["installed"] is None
    assert out["chooser"] == 1


# --------------------------------------------------------------------------------------------- contrast

def _luminance(colour: str) -> float:
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _ratio(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _block(css: str, selector: str) -> dict[str, str]:
    body = css[css.index(selector + " {") + len(selector) + 2:]
    body = body[:body.index("}")]
    return dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", body))


def test_every_accent_and_the_high_contrast_palette_meet_their_ratios():
    css = (INTERFACE / "css" / "appearance.css").read_text(encoding="utf-8")
    surfaces = {"dark": ("#262624", "#302f2c", "#1f1e1c"), "light": ("#faf9f5", "#fffefb")}
    on = {"dark": "#1c1714", "light": "#ffffff"}
    accents = re.findall(r':root\[data-scheme="(dark|light)"\]\[data-accent="(\w+)"\] \{ --accent: (#\w{6}); --accent-strong: (#\w{6}); \}', css)
    assert len(accents) == 12
    for scheme, name, accent, strong in accents:
        for colour in (accent, strong):
            assert min(_ratio(colour, surface) for surface in surfaces[scheme]) >= 4.5, (scheme, name, colour)
            assert _ratio(colour, on[scheme]) >= 4.5, (scheme, name, colour)
    for scheme in ("dark", "light"):
        tokens = _block(css, f':root[data-scheme="{scheme}"][data-contrast="more"]')
        backgrounds = [tokens[key] for key in ("--bg-app", "--bg-elevated", "--bg-hover", "--bg-input", "--bg-user-bubble", "--bg-sidebar")]
        for key in ("--text", "--text-soft", "--text-muted", "--accent"):
            assert min(_ratio(tokens[key], surface) for surface in backgrounds) >= 7, (scheme, key)
        assert _ratio(tokens["--on-accent"], tokens["--accent"]) >= 7
        assert min(_ratio(tokens["--border"], surface) for surface in backgrounds) >= 3
        hc_accents = re.findall(rf':root\[data-scheme="{scheme}"\]\[data-contrast="more"\]\[data-accent="\w+"\] \{{ --accent: (#\w{{6}});', css)
        assert len(hc_accents) == 6
        for colour in hc_accents:
            assert min(_ratio(colour, surface) for surface in backgrounds) >= 7 and _ratio(colour, tokens["--on-accent"]) >= 7
