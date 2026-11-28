"""
The "translation" domain agent: professional translation and localisation with memory — translation memories (TMX),
term bases (TBX, CSV glossaries), CAT / localisation files (XLIFF, PO / POT / MO, Qt .ts, Android strings.xml, iOS
.strings / .xcstrings, JSON / YAML / .properties), documents translated keeping their layout (DOCX / ODT / PPTX /
XLSX, SRT / VTT with their timing), QA in the manner of Xbench, back-translation spot checks and local
machine-translation drafts (Argos Translate / OPUS-MT when installed).

Offered on demand only (engine/domains/framework/on_demand.py): specific words of the trade (memoria di traduzione, XLIFF,
term base, post-editing, Trados, OmegaT...), the file formats of the field (.tmx, .tbx, .xlf, .po, .xcstrings...)
or "@translation". A plain "translate this email" stays with the chat model. Its computed tools live in
engine/domains/humanities/translation/tools.py (logic in engine/domains/humanities/translation); the method is in translation.md. The file
progress read (translation_file) stays in the main loop as a keyword-only tool. Every machine / model translation is
written as a DRAFT to review. CarlEgid's own interface catalogues (interface/i18n) are one of its files
("carlegid:<lang>"). Everything runs offline; owner only.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.arts.writing.agent import AGENT as WRITING
from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, Dependency
from engine.domains.humanities.translation.tools import AGENT_TOOLS, TranslationFileTool  # noqa: F401  (main_tools: the .md)

ENGINE_PIP = "python -m pip install {}   (in CarlEgid's engine environment)"
OPUS_CONVERT = ("python -m pip install transformers torch sentencepiece ctranslate2 && ct2-transformers-converter "
                "--model Helsinki-NLP/opus-mt-en-it --output_dir {} --copy_files source.spm target.spm "
                "(once per language direction, about 300 MB each: only with the user's OK)")

AGENT = load_agent(
    Path(__file__).with_name("translation.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("argostranslate", "Argos Translate", ENGINE, "argostranslate", "offline machine-translation "
                   "drafts (language packages installed once by the user)", "MIT",
                   {"any": ENGINE_PIP.format("argostranslate") + ", then once per direction: argospm update && "
                           "argospm install translate-en_it (about 100 MB each, only with the user's OK)"},
                   url="https://github.com/argosopentech/argos-translate"),
        Dependency("ctranslate2", "CTranslate2", ENGINE, "ctranslate2", "runs OPUS-MT models on the CPU", "MIT",
                   {"any": ENGINE_PIP.format("ctranslate2")}, url="https://github.com/OpenNMT/CTranslate2"),
        Dependency("sentencepiece", "SentencePiece", ENGINE, "sentencepiece", "tokeniser of the OPUS-MT models",
                   "Apache-2.0", {"any": ENGINE_PIP.format("sentencepiece")},
                   url="https://github.com/google/sentencepiece"),
        Dependency("opus_mt_models", "OPUS-MT models (CTranslate2)", PATH, "~/.local/opt/opus-mt",
                   "offline translation models, one folder per direction (en-it, it-en...)", "CC-BY-4.0",
                   {"linux": OPUS_CONVERT.format("~/.local/opt/opus-mt/en-it"),
                    "macos": OPUS_CONVERT.format("~/.local/opt/opus-mt/en-it"),
                    "windows": OPUS_CONVERT.format("%USERPROFILE%\\.local\\opt\\opus-mt\\en-it")},
                   url="https://github.com/Helsinki-NLP/Opus-MT"),
        *(dep for dep in WRITING.dependencies if dep.key in ("java", "languagetool_jar", "languagetool")),
    ),
)
