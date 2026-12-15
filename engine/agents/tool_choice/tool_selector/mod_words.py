"""The words of a request for an interface mod (RG-9, mod_create; split from keywords.py, which uses MOD_REQUEST in
OPTIONAL_KEYWORD_TOOLS): a theme with a colour or contrast word, a panel beside the chat or with the to-dos, a status
line, a slash command, a mod named as such. Multilingual user-input data (Italian and English), matched on the
lower-cased request; the tool is offered only while interface.mods registered it."""

from __future__ import annotations

_THEME = r"(?:themes?|tem[ai])"
_LOOK = (r"(?:high[- ]contrast|alto contrasto|contrast\w*|colou?r\w*|color[ei]|palette|dark|light|scur[oa]|chiar[oa]|"
         r"green|verde|blue|blu|red|ross[oa]|purple|viola|orange|arancion\w|pink|rosa|yellow|giall[oa]|black|ner[oa]|"
         r"white|bianc[oa]|gr[ae]y|grigi[oa]|neon|pastel\w*)")
_PANEL = r"(?:panels?|pannell[oi])"
_MAKE = r"(?:make|create|build|add|draft|design|give me|crea|fammi|fai|aggiungi|prepara|disegna|metti)"
MOD_REQUEST = (rf"\b{_THEME}\b.{{0,40}}\b{_LOOK}\b|\b{_LOOK}\b.{{0,30}}\b{_THEME}\b|"
               rf"\b{_PANEL}\b.{{0,50}}\b(?:to-?dos?|cose da fare|attivit\w+|beside|next to|accanto|side|lato|chat)\b|"
               rf"\b{_MAKE}\w*\b.{{0,30}}\b{_PANEL}\b(?! data)|"
               r"\bstatus[ -]?(?:line|bar|segment)s?\b|\b(?:barra|riga|linea|segmento) di stato\b|"
               r"\bslash[ -]?commands?\b|\bcomand\w* (?:slash|/)|\bcomando personalizzat\w*|"
               r"\binterface mods?\b|\bmods? (?:(?:of|for) (?:the |my )?|dell'|per l')interfac\w*|\bmod_create\b")
