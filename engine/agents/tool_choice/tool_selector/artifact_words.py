"""The words that name an AppliCE (artifact) or the Showcase in every language, and the tools that step aside for
an AppliCE asked for by name (split from keywords.py, which re-exports them)."""

from __future__ import annotations

import re

# The word "artifact" in the 8 languages (docs/ARTIFACTS.md), the name the user sees since 2026-12-14 ("AppliCE", the
# same in the singular, the plural and every language; matched on the lower-cased request, also before a Korean
# particle, AppliCE를, or a Hungarian hyphenated ending, AppliCE-t), the forms people may still type from its first
# week (applici, applices, the Czech applicí, the Hungarian applicét / applicék...; never "applica" or "application")
# and the artifact tools named in a request the interface writes ("Customize")
ARTIFACT_WORDS = (r"artefatt|\bartifacts?\b|\bartefacts?\b|\bartefactos?\b|\bartefatos?\b|\bartefakte?\b|артефакт|"
                  r"工件|アーティファクト|\bapplic(?:e|es|i|í|é\w*)(?![a-zà-ÿ])|\bartifact_(?:read|publish|list)\b")
# The place that lists them ("Vetrina", the Showcase): offers the artifact tools, never makes a turn an artifact turn
# (a shop window is a "vetrina" too)
SHOWCASE_WORDS = (r"\bvetrin[ae]\b|\bshowcase\b|\bvitrine\b|\bschaufenster\b|\bescaparate\b|\betalage\b|"
                  r"\bskyltfönst\w*|\bgablot\w*|\bvýloh\w*|\bvitrin[aeă]\b|\bkirakat\w*|витрин|вітрин|βιτρίν|"
                  r"橱窗|ショーケース|쇼케이스")
# An artifact asked for by name (the owner, 2026-11-15: work in artifacts as in the big chat assistants): the tools
# that would make a FILE instead step aside for that turn, so a small local model publishes the artifact
ARTIFACT_INTENT = re.compile(ARTIFACT_WORDS)
ARTIFACT_RIVALS = frozenset({"create_spreadsheet", "create_document", "create_svg", "create_diagram",
                             "compile_latex", "write_file", "text_to_audio", "speak_with_voice"})   # voice: the studio
# The same rule in the displacement table (displacement.py): always, in a non-coding turn, nothing keeps a rival
DISPLACES = {"intent": ARTIFACT_WORDS, "rivals": dict.fromkeys(sorted(ARTIFACT_RIVALS), "")}
