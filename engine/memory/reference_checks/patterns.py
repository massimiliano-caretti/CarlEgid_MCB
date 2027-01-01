"""
The data of the reference extractor (extract.py): what a checkable reference looks like in a memory, in the languages
of the interface. Tuning the extractor means editing these tables, not its code.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- #
# Shapes of the references
# --------------------------------------------------------------------------- #

# Backticked spans (one line, not a fence)
BACKTICKS = re.compile(r"(?<!`)`([^`\n]{1,240})`(?!`)")
URL = re.compile(r"\bhttps?://[^\s<>\"'`\])}]+", re.IGNORECASE)
URL_TRAILING = ".,;:!?*_"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# A path segment; a folder may hold single spaces before a capital or a digit ("PYTHON CODE/"): only a segment
# followed by "/" does. A last segment with spaces is found by the probe (Reference.tail)
_SEGMENT = r"[\w.@+-]+"
_FOLDER = rf"{_SEGMENT}(?: [A-Z0-9][\w.@+-]*)*/"
ABSOLUTE_PATH = re.compile(rf"(?<![\w.:/~\]\\-])/(?:{_FOLDER})+(?:{_SEGMENT})?")
HOME_PATH = re.compile(rf"(?<![\w/~])~/(?:{_FOLDER})*(?:{_SEGMENT})?")
TAIL_CHARS = 60                    # text after an unquoted path, for a last segment with spaces
RELATIVE_PATH = re.compile(rf"(?<![\w/.~@:\\-])(?:\.\.?/)?{_SEGMENT}(?:/{_SEGMENT})+/?")
WINDOWS_PATH = re.compile(r"(?<![\w])[A-Za-z]:\\[^\s`\"'<>|]+")
PATH_TRAILING = ".,;:!?)"
WHOLE_PATH_STARTS = ("/", "~/", "./", "../")      # a backticked span starting so is one path, spaces included
FILE_EXTENSION = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,7}$")
DIGITS = re.compile(r"^[\d.,:-]*$")
# Source files whose functions and classes can be looked up
CODE_EXTENSIONS = ("py", "pyi", "js", "mjs", "cjs", "ts", "tsx", "jsx", "go", "rs", "java", "kt", "c", "h", "cc",
                   "cpp", "hpp", "cs", "rb", "php", "jl", "sh", "swift", "lua", "r", "m", "scala", "dart")
_CODE_FILE = rf"(?:\.\.?/|~/|/)?(?:{_SEGMENT}/)*[\w@+-]+\.(?:{'|'.join(CODE_EXTENSIONS)})"
_NAME = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?"
# "engine/x.py:recall", "x.py::Class.method", "x.js#render"
SYMBOL_IN_FILE = re.compile(rf"(?<![\w/.-])(?P<path>{_CODE_FILE})(?:::|:|#)(?P<name>{_NAME})(?:\(\))?(?!\w)")
# "`recall` in engine/x.py", "recall() in x.py", "the function recall in x.py", "la funzione `recall` nel file x.py"
SYMBOL_WORDS = ("function", "class", "method", "def", "funzione", "classe", "metodo", "fonction", "méthode", "función",
                "clase", "método", "funktion", "klasse", "methode", "função")
IN_WORDS = ("in", "inside", "of", "from", "nel", "nello", "nella", "nei", "dentro", "del", "dello", "della", "di",
            "dans", "de", "en", "im", "aus", "em", "no", "na", "da")
_IN = rf"(?:(?:is|è|sta|lives|defined|definit[ao]|est|está|ist|fica)\s+)?(?:{'|'.join(IN_WORDS)})\s+(?:(?:the|il|lo|la|le|der|die|das|el|o|a)\s+)?(?:(?:file|module|modulo|fichier|archivo|datei|arquivo)\s+)?"
SYMBOL_NEAR_FILE = re.compile(
    rf"(?:(?:{'|'.join(SYMBOL_WORDS)})\s+`?(?P<n1>{_NAME})(?:\(\))?`?|`(?P<n2>{_NAME})(?:\(\))?`|(?<![\w.])(?P<n3>{_NAME})\(\))"
    rf"\s+{_IN}`?(?P<path>{_CODE_FILE})`?", re.IGNORECASE)
# A dotted name: a settings key ("memory.recall_top_k") or a module path ("engine.memory.turn_recall.recall")
DOTTED = re.compile(r"(?<![\w./-])(?P<key>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)(?P<call>\(\))?(?![\w/-]|\.\w)")
# How a definition of NAME starts in a source file (Python, JavaScript / TypeScript, Go, Rust, C-like, Ruby, Julia)
# (NAME is replaced by the escaped name; compiled with re.MULTILINE)
DEFINITION = (r"(?:^|[\s;{(])(?:(?:async\s+)?def|class|function\*?|func|fn|struct|enum|trait|interface|type|const|let|"
              r"var|module|sub)\s+NAME\b|^\s*(?:export\s+)?(?:async\s+)?(?:static\s+)?(?:get\s+|set\s+)?NAME\s*"
              r"(?:\([^)\n]*\)\s*\{|=\s*(?:async\s+)?(?:function\b|\())|^\s*NAME\s*[:=]")

# --------------------------------------------------------------------------- #
# Settings keys
# --------------------------------------------------------------------------- #

# Words that make a dotted name a setting although the schema has no such key (a key that was removed)
SETTING_WORDS = re.compile(r"\b(?:settings?|config\w*|key|option|switch|flag|impostazion\w*|chiave|opzion\w*|"
                           r"interruttore|paramet\w*|réglage\w*|clé|ajuste\w*|clave|einstellung\w*|schlüssel|"
                           r"configuração|chave|settings\.(?:local\.)?yaml)\b", re.IGNORECASE)
SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|\n")
# Never a settings key: a file name written without a folder ("memory.md", "agent.log")
NOT_SETTING_ENDINGS = frozenset({"md", "py", "js", "json", "yaml", "yml", "txt", "log", "sh", "toml", "ini", "cfg",
                                 "csv", "html", "css", "db", "sqlite", "sqlite3", "pdf", "png", "jpg", "zip", "lock"})
# "= 5", ": true", "is now `auto`", "è 8", "set to off", "vale 0.4"
SETTING_VALUE = re.compile(
    r"`?\s*(?P<link>==?|:|\bis(?:\s+now|\s+set\s+to)?\b|\bwas\b|\bset\s+to\b|\bto\b|\bequals\b|\bè\b|\bera\b|\bvale\b|"
    r"\bimpostat[oa]\s+a\b|\ba\b|\best\b|\bes\b|\bist\b|\bauf\b|\bé\b)\s*"
    r"(?:`(?P<q1>[^`\n]{0,80})`|\"(?P<q2>[^\"\n]{0,80})\"|'(?P<q3>[^'\n]{0,80})'|(?P<bare>-?[\w.:/+-]{1,80}))",
    re.IGNORECASE)
STRONG_LINKS = frozenset({"=", "==", ":"})
TRUE_WORDS = frozenset({"true", "on", "yes", "enabled", "vero", "sì", "si", "acceso", "attivo", "oui", "ja", "sim"})
FALSE_WORDS = frozenset({"false", "off", "no", "disabled", "falso", "spento", "disattivo", "non", "nein", "não", "nao"})
SECRET_KEY = re.compile(r"(?:key|token|secret|password|passwd|credential|cookie)", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Programs
# --------------------------------------------------------------------------- #

# Words saying a backticked name is a program ("run `ffmpeg`", "il comando `git`")
PROGRAM_WORDS = re.compile(r"\b(?:program\w*|command\w*|binar\w*|executable|CLI|execute\w*|launch\w*|invoke\w*|"
                           r"install\w*|comand\w*|eseguibil\w*|esegu\w*|lancia\w*|avvia\w*|commande\w*|programme\w*|"
                           r"ejecut\w*|befehl\w*|ausführ\w*|programm\w*|execut\w*)\b", re.IGNORECASE)
# "run `make test`": the verb right before the span
PROGRAM_VERB_BEFORE = re.compile(r"\b(?:run|execute|launch|esegui|lancia|avvia|exécute[rz]?|lance[rz]?|ejecuta|"
                                 r"ausführen|starte|executa)\s*$", re.IGNORECASE)
# "the function `recall`": a name of code, never a program
SYMBOL_BEFORE = re.compile(rf"\b(?:{'|'.join(SYMBOL_WORDS)}|tool|strumento)\s*$", re.IGNORECASE)
PROGRAM_WINDOW = 48                 # characters around a backticked span searched for those words
PROGRAM_NAME = re.compile(r"^[a-z0-9][a-z0-9+-]*(?:\.\d+)*$")        # no "_": that is a name of code
# "the ffmpeg program", "il programma ffmpeg", "the command git", "le programme pandoc"
PROGRAM_PHRASES = (
    re.compile(r"\b(?:the|le|el|der|das|o)\s+(?P<name>[a-z][\w.+-]{1,30})\s+(?:program|command|binary|executable|CLI|"
               r"programme|commande|programa|comando|Programm|Befehl)\b", re.IGNORECASE),
    re.compile(r"\b(?:the\s+)?(?:program|command|binary|executable|programma|comando|eseguibile|programme|commande|"
               r"programa|Programm|Befehl)\s+`?(?P<name>[a-z][\w.+-]{1,30})`?(?![\w/])", re.IGNORECASE),
)
# Never a program name: words of a sentence, shell builtins and functions, code keywords
NOT_PROGRAMS = frozenset("""
a an the this that these those my your our his her its their same new old main first last next previous following
above below given whole entire other another each every any some own default custom real usual right wrong full
short long simple single external internal local remote shell terminal system user line prompt key that's which
il lo la i gli le un una uno questo questa quel quello quella stesso stessa nuovo nuova vecchio principale primo
ultimo seguente precedente sopra sotto intero altro ogni suo sua mio mia tuo tua di da del della che per con su
le la les un une ce cette mon ton son el los las una este esta der die das ein eine dieser diese o os um uma
is was be are to of in on for and or not with as at by from it if then else
cd export source alias unalias set unset ulimit exit type read history fg bg jobs wait eval exec pushd popd shift
trap umask builtin command declare local return break continue nvm conda
def class import return function const let var async await yield lambda pass raise try except finally while for
if elif else switch case new delete true false null none undefined self this super print select insert update
""".split())
# Folders searched besides PATH (installers put programs there; the engine's PATH may lack them)
EXTRA_PROGRAM_DIRS = ("~/.local/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin", "/snap/bin",
                      "/opt/homebrew/bin")
