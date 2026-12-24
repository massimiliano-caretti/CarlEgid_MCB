"""
Collects every translatable string of CarlEgid and checks the language catalogs.

English is the source language. Translatable strings are:
  - interface/js/**/*.js      first argument of t("...") and mark("...")
  - interface/index.html      elements marked with data-i18n / data-i18n-title / -placeholder / -aria-label
  - engine/**/*.py            first argument of msg("...") and mark("...") (text the engine sends to the interface)

Usage (from the project root):
    python scripts/i18n/extract_i18n.py            # writes interface/i18n/keys.json and prints a summary
    python scripts/i18n/extract_i18n.py --check    # exit code 1 when a catalog misses keys or breaks placeholders
    python scripts/i18n/extract_i18n.py --prune    # also removes from the catalogs the keys no longer used

A catalog is interface/i18n/<code>.json: {"English source": "translation", ...}. A missing key is shown in English.
A page that loads on demand keeps the strings only its own files use in interface/i18n/pages/<page>/<code>.json
(PAGE_CATALOGS; fetched by interface/js/i18n/page_catalog.js when the page opens), so the start-up catalog does not
carry them.
"""

from __future__ import annotations

import argparse
import ast
import functools
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
if str(PROJECT_DIR) not in sys.path:                   # engine/core/foreign_dirs.py (stdlib only)
    sys.path.insert(0, str(PROJECT_DIR))
INTERFACE_DIR = PROJECT_DIR / "interface"
CATALOG_DIR = INTERFACE_DIR / "i18n"
KEYS_FILE = CATALOG_DIR / "keys.json"
INDEX_JS = INTERFACE_DIR / "js" / "i18n" / "index.js"
LANGUAGE_ENTRY = re.compile(r'\{\s*code:\s*"([a-z]{2,3}(?:-[A-Za-z]+)?)"\s*,\s*name:\s*"([^"]+)"\s*,\s*locale:\s*"([^"]+)"\s*\}')


def interface_languages() -> list[dict[str, str]]:
    """The LANGUAGES of interface/js/i18n/index.js, in order (English included): the one list of the languages."""
    source = INDEX_JS.read_text(encoding="utf-8")
    block = source[source.index("export const LANGUAGES"):]
    block = block[:block.index("];")]
    return [{"code": code, "name": name, "locale": locale} for code, name, locale in LANGUAGE_ENTRY.findall(block)]


# Every interface language but English (the source) has catalogs (scripts/i18n/language_tools.py adds one)
LANGUAGES = tuple(language["code"] for language in interface_languages() if language["code"] != "en")
# page -> the files whose strings, when used nowhere else, live in the page's own catalog (loaded when it opens)
PAGE_CATALOGS = {"training": ("interface/js/components/training_",),
                 "updates": ("interface/js/components/updates_settings", "interface/js/components/update_notice",
                             "engine/app/updates",
                             "engine/app/update_apply", "engine/api/routes/system/updates.py"),   # Settings > Updates
                 "model_arena": ("interface/js/components/model_arena_", "engine/llm/model_arena/",
                                 "engine/api/routes/system/model_arena.py",
                                 "engine/api/routes/system/eval_lab.py"),        # its evaluation lab (LAB-1)
                 "skills": ("interface/js/components/skill_editor",            # the skills editor (UNS-15)
                            "engine/memory/skill_spec.py", "engine/memory/skill_editor/portable.py",   # the Skills
                            "engine/memory/skill_editor/creator.py",                 # page, creator, import (SKC-1)
                            "engine/memory/skill_editor/install_review.py",          # the install's safety review
                            "interface/js/components/skill_install_review",
                            "engine/integrations/skill_catalog.py", "engine/api/routes/knowledge/skill_creator.py",
                            "engine/api/routes/integrations/skill_catalog.py"),
                 "llamacpp": ("interface/js/components/llamacpp_switches",
                              "interface/js/components/llamacpp_accelerator",      # accelerator and builds (UNS-29)
                              "interface/js/components/llamacpp_drafter"),         # the drafter rule (INF-6)
                 "api_monitor": ("interface/js/components/api_monitor_",),
                 "metrics": ("interface/js/components/metrics_",),                  # the live metrics page
                 "team_channels": ("interface/js/components/team_channels_",),     # the team channels (FEAT-18)
                 "chat_options": ("interface/js/components/chat_options_",),
                 "data_builder": ("interface/js/components/data_builder_",),
                 "pronunciation": ("interface/js/components/pronunciation_", "engine/assistant/speech/pronunciation",
                                   "engine/api/routes/devices/pronunciation.py"),
                 "research_plan": ("interface/js/components/research_plan_",),
                 "graph_pause": ("interface/js/components/graph_pause_",),    # a script graph's pause (PC-6.2)
                 "talk_with": ("interface/js/components/talk_with",),     # the container add-on's dropdown
                 "desktop_agent": ("interface/js/components/desktop_chip", "engine/api/routes/system/desktop_capture.py", "engine/api/routes/system/desktop_overlay.py",
                                   "engine/tools/desktop/app_grants.py",    # the chat's Desktop chip, its per-app card
                                   "interface/js/components/desktop_voice",    # and the Desktop voice (DESK-10)
                                   "interface/js/components/desktop_overlay",  # the overlay's bar and ink (DESK-05)
                                   "interface/js/components/desktop_ink"),
                 "replay": ("interface/js/components/replay_card", "engine/agents/replay/",     # redo and compare,
                            "engine/api/routes/chat/replay.py"),                               # the suite (SG-4)
                 "skill_evals": ("interface/js/components/skill_evals", "engine/memory/skill_evals/",
                                 "engine/api/routes/knowledge/skill_evals.py"),   # the Skill Creator's tests (SKC-2)
                 "gallery": ("interface/js/components/gallery_",),                    # the Gallery page (UNS-12)
                 "palette": ("interface/js/components/command_palette",),       # the command palette (UNS-19)
                 "sidebar_order": ("interface/js/components/sidebar_order",),  # dragging the pinned chats (UNS-19)
                 "media_studio": ("interface/js/components/media_studio_", "engine/api/media_studio/",
                                  "engine/api/routes/files/media_studio.py"),   # the Media studio (UNS-11)
                 "invites": ("interface/js/components/invites_", "engine/security/auth/invites.py",
                             "engine/api/routes/system/invites.py"),            # invite codes, phone QR (UNS-22)
                 "model_hub": ("interface/js/components/model_hub_",                # the Model Hub page (UNS-9)
                               "interface/js/components/hub_token_settings"),   # and its token (UNS-D1)
                 "appearance": ("interface/js/components/appearance_", "interface/js/components/settings_search",
                                "engine/api/routes/system/appearance.py"),      # appearance and settings search (UNS-20)
                 "live_tuner": ("interface/js/components/live_tuner", "interface/js/audio/pitch_yin"),   # I181
                 "cache_cleanup": ("interface/js/components/cache_cleanup_", "engine/maintenance/cache_cleanup/",
                                   "engine/api/routes/system/cache_cleanup.py"),   # the Cache cleanup (UNS-25)
                 "model_sources": ("interface/js/components/model_sources_", "engine/llm/loaders/",   # UNS-27
                                   "engine/api/routes/system/model_folders.py",
                                   "engine/api/routes/system/model_providers.py"),
                 "browser_pane": ("interface/js/components/browser_pane", "engine/integrations/browser/pane_",
                                  "engine/api/routes/integrations/browser_pane.py"),   # the browser pane (UNS-26)
                 "agents_map": ("interface/js/components/agents_map", "engine/agents/runs/agent_board.py",
                                "engine/api/routes/chat/agent_map.py",              # the agents map (AGM-1)
                                "engine/api/routes/chat/agent_projects.py"),        # its projects (PC-7.1)
                 "mcp_approval": ("interface/js/components/mcp_approval",),   # OAuth of mcp-serve --http (MCPP-C4)
                 "sso": ("interface/js/components/sso_settings_",),             # the company sign-in (PC-4.2)
                 "admin": ("interface/js/components/admin_", "engine/api/routes/system/admin.py",
                           "engine/security/auth/admin_people.py"),             # the admin panel (PC-4.4)
                 "collection_groups": ("interface/js/components/documents_groups",   # collections shared with groups
                                       "engine/knowledge/index_collection_groups"),  # (PC-4.3)
                 "models_engines": ("interface/js/components/models_engines_", "engine/api/models_engines.py",
                                    "engine/api/routes/system/models_engines.py"),   # Settings > Models and engines (E3a)
                 "live_checks": ("interface/js/components/live_checks_", "engine/maintenance/live_checks",
                                 "engine/api/routes/system/live_checks.py"),       # the Live checks page
                 "security": ("interface/js/components/security_status", "engine/maintenance/security_status",
                              "engine/maintenance/private_files", "engine/maintenance/audit_checkpoint",
                              "engine/maintenance/disk_encryption", "engine/sandbox/core/self_test"),   # SR26-38
                 "setup_check": ("interface/js/components/setup_check", "engine/maintenance/setup_check",
                                 "engine/maintenance/setup_advice"),                # the Setup check (EV-10)
                 "context_panel": ("interface/js/components/context_panel",)}  # the context ring's panel

JS_CALL = re.compile(r"""(?<![\w$.])(?:t|mark)\(\s*("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\$]|\\.)*`)""")
PLACEHOLDER = re.compile(r"\{(\w+)\}")
HTML_ATTRIBUTES = {"data-i18n-title": "title", "data-i18n-placeholder": "placeholder", "data-i18n-aria-label": "aria-label"}
VOID_TAGS = {"br", "img", "input", "meta", "link", "hr", "source", "path", "circle", "rect", "line", "polyline"}


def decode_js_string(literal: str) -> str:
    """Value of a JavaScript string literal (double, single or back quotes without interpolation)."""
    body = literal[1:-1]
    if literal[0] != '"':
        body = body.replace('\\"', '"').replace('"', '\\"')
        body = body.replace("\\'", "'").replace("\\`", "`")
    return json.loads(f'"{body}"'.replace("\n", "\\n"))


def _own(folder: Path, pattern: str) -> list[Path]:
    """The files of CarlEgid's own tree below folder, sorted: never a foreign folder's (engine/core/foreign_dirs.py)."""
    from engine.core.foreign_dirs import checker

    inside = checker(folder)
    return sorted(path for path in folder.rglob(pattern) if not inside(path.relative_to(folder).parts))


def javascript_keys() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in _own(INTERFACE_DIR / "js", "*.js"):
        for match in JS_CALL.finditer(path.read_text(encoding="utf-8")):
            try:
                key = decode_js_string(match.group(1))
            except ValueError:
                print(f"warning: cannot read the string {match.group(1)[:60]!r} in {path.name}", file=sys.stderr)
                continue
            if key.strip():
                found.setdefault(key, set()).add(str(path.relative_to(PROJECT_DIR)))
    return found


class _MarkedText(HTMLParser):
    """Collects the texts of elements marked with data-i18n and the marked attributes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.keys: list[str] = []
        self._stack: list[tuple[str, bool, list[str]]] = []        # (tag, marked, text pieces)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        for marker, real in HTML_ATTRIBUTES.items():
            if marker in attributes:
                self.keys.append((attributes[marker] or attributes.get(real) or "").strip())
        if tag in VOID_TAGS:
            return
        explicit = attributes.get("data-i18n")
        if explicit:
            self.keys.append(explicit.strip())
        self._stack.append((tag, "data-i18n" in attributes and not explicit, []))

    def handle_data(self, data):
        if self._stack and self._stack[-1][1]:
            self._stack[-1][2].append(data)

    def handle_endtag(self, tag):
        while self._stack:
            name, marked, pieces = self._stack.pop()
            if marked:
                self.keys.append(" ".join("".join(pieces).split()))
            if name == tag:
                break


def html_keys() -> dict[str, set[str]]:
    parser = _MarkedText()
    parser.feed((INTERFACE_DIR / "index.html").read_text(encoding="utf-8"))
    return {key: {"interface/index.html"} for key in parser.keys if key}


def python_keys() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in _own(PROJECT_DIR / "engine", "*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            print(f"warning: {path}: {exc}", file=sys.stderr)
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("msg", "mark") and node.args):
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                if first.value.strip():
                    found.setdefault(first.value, set()).add(str(path.relative_to(PROJECT_DIR)))
            elif node.func.id == "msg" and isinstance(first, (ast.Name, ast.Subscript, ast.Attribute)):
                continue                        # msg(CONSTANT): the constant's text is collected where it is mark()-ed
            else:
                print(f"warning: {path.relative_to(PROJECT_DIR)}:{node.lineno}: {node.func.id}() needs a literal string "
                      "(no f-string, no variable)", file=sys.stderr)
    return found


def collect_keys() -> dict[str, set[str]]:
    keys: dict[str, set[str]] = {}
    for source in (javascript_keys(), html_keys(), python_keys()):
        for key, files in source.items():
            keys.setdefault(key, set()).update(files)
    return keys


def page_of(files: set[str]) -> str:
    """The page whose own catalog keeps a string used only in these files ("" = the start-up catalog)."""
    for page, prefixes in PAGE_CATALOGS.items():
        if files and all(any(name.startswith(prefix) for prefix in prefixes) for name in files):
            return page
    return ""


def catalog_path(code: str, page: str = "") -> Path:
    return CATALOG_DIR / "pages" / page / f"{code}.json" if page else CATALOG_DIR / f"{code}.json"


@functools.lru_cache(maxsize=1)
def _sources() -> dict[str, frozenset[str]]:
    return {key: frozenset(files) for key, files in collect_keys().items()}


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def catalog_problems(keys: set[str], code: str, sources: dict | None = None) -> tuple[list[str], list[str], list[str]]:
    """(missing keys, keys no longer used or in the wrong catalog, translations whose {placeholders} differ from the
    source), over the start-up catalog and the pages' own ones."""
    sources = _sources() if sources is None else sources
    home = {key: page_of(set(sources.get(key, ()))) for key in keys}
    catalogs = {page: _read(catalog_path(code, page)) for page in ("", *PAGE_CATALOGS)}
    if catalogs[""] is None:
        return sorted(keys), [], []
    catalogs = {page: catalog or {} for page, catalog in catalogs.items()}
    found = {key: catalogs[home[key]].get(key, "") for key in keys}
    missing = sorted(key for key in keys if not str(found[key]).strip())
    unused = sorted(key for page, catalog in catalogs.items() for key in catalog if home.get(key) != page)
    broken = sorted(key for key in keys if found[key]
                    and set(PLACEHOLDER.findall(key)) != set(PLACEHOLDER.findall(str(found[key]))))
    return missing, unused, broken


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract the translatable strings and check the language catalogs")
    parser.add_argument("--check", action="store_true", help="fail when a catalog is incomplete or breaks placeholders")
    parser.add_argument("--prune", action="store_true", help="remove from the catalogs the keys that are no longer used")
    args = parser.parse_args()

    keys = collect_keys()
    CATALOG_DIR.mkdir(parents=True, exist_ok=True)
    KEYS_FILE.write_text(json.dumps(sorted(keys), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(keys)} translatable strings -> {KEYS_FILE.relative_to(PROJECT_DIR)}")

    failed = False
    sources = {key: frozenset(files) for key, files in keys.items()}
    for code in LANGUAGES:
        missing, unused, broken = catalog_problems(set(keys), code, sources)
        state = "ok" if not (missing or broken) else "INCOMPLETE"
        print(f"  {code}: {state} - {len(missing)} missing, {len(broken)} with wrong placeholders, {len(unused)} unused")
        for key in (missing[:5] if args.check else []):
            print(f"      missing: {key[:90]!r}")
        for key in broken[:5]:
            print(f"      placeholders differ: {key[:90]!r}")
        failed = failed or bool(missing or broken)
        if args.prune and unused:
            for page in ("", *PAGE_CATALOGS):
                path = catalog_path(code, page)
                catalog = _read(path)
                if catalog is None:
                    continue
                kept = {k: v for k, v in catalog.items() if k in keys and page_of(set(sources[k])) == page}
                # the shape the catalogs keep: start-up one spaced line, pages compact (language_tools._write)
                separators = (",", ":") if page else (", ", ": ")
                path.write_text(json.dumps(kept, ensure_ascii=False, separators=separators) + "\n", encoding="utf-8")
    if args.check and failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
