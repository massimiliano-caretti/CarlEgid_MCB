"""
The "writing" domain agent: writing and communication — journalism (news, crime, sport, reportage), creative writing,
novels and manuscripts, science communication, newspapers, magazines, editorial series and publishing.

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the trade (manoscritto, Gulpease, comunicato
stampa, inverted pyramid, ONIX, Scrivener...), the file formats of writing software (.scriv, .msk, novelWriter, NITF,
ONIX) or "@writing". Its computed tools live in engine/domains/arts/writing/tools/ (logic in engine/domains/arts/writing); the method,
the ethics of journalism and the publishing rules are in writing.md. Two simple reads stay in the main loop
as keyword-only tools (readability and word counts: "indice Gulpease di questo testo" needs no delegation).
Publishing online (WordPress) happens only on the user's confirmation and online consent, as a draft by default.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, Dependency, OnlineService
from engine.domains.arts.writing.tools import AGENT_TOOLS, WritingReadabilityTool, WritingStatsTool  # noqa: F401  (main_tools: the .md)

WORDPRESS = OnlineService(
    "wordpress", "WordPress (your site)", "create a post on your own WordPress site through its REST API",
    consent=True, note="posts are drafts unless you ask to publish; the application password stays in CarlEgid's "
                       "secrets")

JRE_INSTALL = {"linux": "sudo apt install default-jre", "windows": "winget install EclipseAdoptium.Temurin.21.JRE",
               "macos": "brew install openjdk"}

AGENT = load_agent(
    Path(__file__).with_name("writing.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("pandoc", "Pandoc", PROGRAM, "pandoc", "document conversions (Markdown, DOCX, ODT, LaTeX, EPUB, "
                   "JATS)", "GPL-2.0+", {"linux": "sudo apt install pandoc", "windows": "winget install "
                   "JohnMacFarlane.Pandoc", "macos": "brew install pandoc"}, url="https://pandoc.org"),
        Dependency("libreoffice", "LibreOffice", PROGRAM, "soffice|libreoffice", "headless conversions to PDF / DOCX "
                   "/ ODT / RTF", "MPL-2.0", {"linux": "sudo apt install libreoffice", "windows": "winget install "
                   "TheDocumentFoundation.LibreOffice", "macos": "brew install --cask libreoffice"},
                   url="https://www.libreoffice.org"),
        Dependency("calibre", "Calibre (ebook-convert)", PROGRAM, "ebook-convert", "e-book conversions (EPUB, MOBI, "
                   "AZW3, PDF)", "GPL-3.0", {"linux": "sudo apt install calibre", "windows": "winget install "
                   "calibre.calibre", "macos": "brew install --cask calibre"}, url="https://calibre-ebook.com"),
        Dependency("epubcheck", "EPUBCheck", PROGRAM, "epubcheck", "the reference validator of EPUB files",
                   "BSD-3-Clause", {"linux": "sudo apt install epubcheck", "macos": "brew install epubcheck",
                                    "windows": "download the zip from https://github.com/w3c/epubcheck/releases and "
                                               "unzip it into %USERPROFILE%\\.local\\opt\\epubcheck (needs Java: "
                                               "winget install EclipseAdoptium.Temurin.21.JRE)"},
                   url="https://www.w3.org/publishing/epubcheck/"),
        Dependency("java", "Java runtime", PROGRAM, "java", "runs LanguageTool and EPUBCheck", "GPL-2.0 with "
                   "Classpath Exception", JRE_INSTALL, url="https://adoptium.net"),
        Dependency("languagetool_jar", "LanguageTool (offline)", PATH,
                   "~/.local/opt/LanguageTool/languagetool-commandline.jar", "grammar and style checks offline "
                   "(Italian, English and 30 languages)", "LGPL-2.1+",
                   {"linux": "wget https://languagetool.org/download/LanguageTool-stable.zip && unzip "
                             "LanguageTool-stable.zip -d ~/.local/opt && mv ~/.local/opt/LanguageTool-*/ "
                             "~/.local/opt/LanguageTool (about 250 MB; needs Java 17+)",
                    "windows": "download https://languagetool.org/download/LanguageTool-stable.zip and unzip it as "
                               "%USERPROFILE%\\.local\\opt\\LanguageTool (about 250 MB; needs Java 17+)"},
                   url="https://languagetool.org/download/", oses=("linux", "windows")),
        Dependency("languagetool", "LanguageTool (offline)", PROGRAM, "languagetool", "grammar and style checks "
                   "offline (Italian, English and 30 languages)", "LGPL-2.1+", {"macos": "brew install languagetool"},
                   url="https://languagetool.org", oses=("macos",)),
        Dependency("hunspell", "Hunspell", PROGRAM, "hunspell", "spelling check with the system dictionaries",
                   "MPL-1.1 / GPL-2.0+ / LGPL-2.1+", {"linux": "sudo apt install hunspell",
                                                      "macos": "brew install hunspell"},
                   url="https://hunspell.github.io", oses=("linux", "macos")),
        Dependency("hunspell_it", "Hunspell Italian dictionary", PATH, "/usr/share/hunspell/it_IT.dic",
                   "Italian spelling for Hunspell", "GPL-3.0", {"linux": "sudo apt install hunspell-it"},
                   url="https://github.com/LibreOffice/dictionaries/tree/master/it_IT", oses=("linux",)),
        Dependency("hunspell_it_mac", "Hunspell Italian dictionary", PATH, "~/Library/Spelling/it_IT.dic",
                   "Italian spelling for Hunspell", "GPL-3.0",
                   {"macos": "download it_IT.dic and it_IT.aff from "
                             "https://github.com/LibreOffice/dictionaries/tree/master/it_IT into ~/Library/Spelling"},
                   url="https://github.com/LibreOffice/dictionaries/tree/master/it_IT", oses=("macos",)),
        Dependency("pyphen", "Pyphen", ENGINE, "pyphen", "English syllable counts from a hyphenation dictionary "
                   "(more precise Flesch scores; a documented rule is used without it)", "GPL-2.0+ / LGPL-2.1+ / "
                   "MPL-1.1", {"any": "pip install pyphen (in CarlEgid's engine environment)"},
                   url="https://pyphen.org"),
    ),
    online=(WORDPRESS,),
)
