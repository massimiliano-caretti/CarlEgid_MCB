"""
DESK-09's instant desktop commands: a deterministic Italian and English grammar from what the owner typed to ONE
desktop command, or to none. Pure: no I/O, no clock, the standard library only; imported only by instant.py, itself
imported only in a chat with the Desktop chip on (desktop_agent.enabled), never at start-up.

  parse(text)              the command the words name by themselves, or None (the turn goes to the model, as before)
  resolve(command, moment) what depends on the moment: the browser keys (back, forward, reload, tabs, find) only when
                           a known browser holds the focus; a repeat only within REPEAT_S of a scroll (or of a
                           repeatable key); None otherwise
  interpret(text, moment)  both

Told apart, never guessed:
  dictation   "scrivi la frase scorri in basso", "scrivi: ...", "scrivi 'ciao'", "digita ...", "type ...": ONLY the text
              is typed, whatever words it holds. A plain "scrivi una mail a ..." asks the model to compose: none
  quotes      outside a dictation, quoted words are mentioned, not ordered: none
  negations   "non scorrere", "don't scroll", "mai", "never", "senza"...: none, nothing is done
  questions   a "?" only after a polite opener ("puoi scorrere in basso?"); otherwise none
  ambiguity   the whole sentence must be one command: a word left over, two commands, an unknown key: none.
              "avanti" / "vai avanti" (also "go on"), "ingrandisci" (also "maximise"), "pagina successiva" (also a
              results page) are left to the model
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

REPEAT_S = 15.0                              # "ancora" / "ancora un po'" refer to a command at most this old
SCROLL_DEFAULT, SCROLL_SMALL, SCROLL_LARGE = 5, 2, 15     # wheel steps
MAX_SCROLL = 50
MAX_TEXT = 2000                              # a longer dictation goes to the model
BROWSERS = re.compile(r"(?<![a-z])(firefox|navigator|chromium|chrome|brave|vivaldi|opera|epiphany|msedge|"
                      r"microsoft-edge|edge|librewolf|waterfox|falkon|konqueror|midori|floorp|zen|tor browser|"
                      r"web browser)(?![a-z])")
# verb -> its keys (actions.VERBS where it has them)
VERB_KEYS = {"new_tab": "ctrl+t", "close_tab": "ctrl+w", "next_tab": "ctrl+Tab", "previous_tab": "ctrl+shift+Tab",
             "reopen_tab": "ctrl+shift+t", "zoom_in": "ctrl+plus", "zoom_out": "ctrl+minus", "zoom_reset": "ctrl+0",
             "find": "ctrl+f", "back": "alt+Left", "forward": "alt+Right", "reload": "F5"}
BROWSER_VERBS = {"new_tab", "close_tab", "next_tab", "previous_tab", "reopen_tab", "tab_n", "find", "back", "forward",
                 "reload"}
REPEATABLE = {"zoom_in", "zoom_out", "next_tab", "previous_tab", "back", "forward"}


@dataclass(frozen=True)
class Command:
    kind: str                    # scroll | key | type | click | open | repeat
    lang: str                    # it | en: the reply's language
    direction: str = ""          # scroll: up | down | left | right
    clicks: int = 0              # scroll: wheel steps
    keys: str = ""               # key: the xdotool combination
    verb: str = ""               # key: the named action (VERB_KEYS, tab_n) or "" for a combination named key by key
    number: int = 0              # tab_n: the tab
    text: str = ""               # type: the dictated text, exactly
    button: str = ""             # click: left | right | middle
    count: int = 1               # click: 1, 2 for a double click
    target: str = ""             # open: the app's name, the folder, the address, as written
    open_as: str = ""            # open: app | folder | site | "" (whichever exists, only one)
    fraction: float = 0.0        # repeat: 1.0 again, 0.5 "ancora un po'"
    scroll_only: bool = False    # repeat: only a scroll repeats ("scorri ancora")

    @property
    def browser_only(self) -> bool:
        return self.kind == "key" and self.verb in BROWSER_VERBS

    def describe(self) -> str:
        """A compact form (the table test's expected column)."""
        if self.kind == "scroll":
            return f"scroll {self.direction} {self.clicks}"
        if self.kind == "key":
            return f"key {self.keys}"
        if self.kind == "type":
            return f"type {self.text}"
        if self.kind == "click":
            return f"click {self.button} {self.count}"
        if self.kind == "open":
            return f"open {self.open_as or 'any'} {self.target}"
        return f"repeat {self.fraction:g}{' ' + self.direction if self.direction else ''}"


@dataclass(frozen=True)
class Moment:
    """What a command depends on now: the focused program, the chat's last instant command and when."""

    app: str = ""
    last: Command | None = None
    last_at: float = 0.0
    now: float = 0.0


# --------------------------------------------------------------------------- #
# Words
# --------------------------------------------------------------------------- #

NUMBERS = {"uno": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8,
           "nove": 9, "dieci": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
           "eight": 8, "nine": 9, "ten": 10}
NUM = r"(\d{1,2}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"
POLITE_START = re.compile(r"^(?:(?:ehi |hey |ok |okay )?carlegid[,:]?\s+|per favore,?\s+|"
                          r"per piacere,?\s+|perfavore,?\s+|please,?\s+|kindly\s+|ora\s+|adesso\s+|now\s+|ok,?\s+|"
                          r"okay,?\s+)", re.I)
ASKING_START = re.compile(r"^(?:puoi|potresti|riesci a|mi puoi|me lo puoi|can you|could you|would you|will you)\s+", re.I)
POLITE_END = re.compile(r"(?:,?\s+(?:per favore|per piacere|perfavore|grazie|please|thanks|thank you|ora|adesso|now|"
                        r"subito|carlegid))$", re.I)
NEGATIONS = {"non", "mai", "nessuno", "nessuna", "niente", "nulla", "evita", "evitare", "smetti", "smettere", "senza",
             "neanche", "nemmeno", "neppure", "no", "not", "never", "don't", "dont", "do not", "doesn't", "avoid",
             "without", "nothing", "stop", "aspetta", "wait"}
DICTATION = re.compile(r"^(?P<verb>scrivi|scrivere|digita|digitare|inserisci|inserire|type|write|insert)\b(?P<rest>.*)$",
                       re.I | re.S)
ALWAYS_DICTATION = {"digita", "digitare", "type"}
TEXT_MARKERS = re.compile(r"^(?:la frase|il testo|le parole|la parola|questa frase|questo testo|the text|the sentence|"
                          r"the words|the word|the phrase|this text|this sentence)\b\s*", re.I)
CONNECTIVES = {"di", "del", "della", "dello", "dei", "delle", "degli", "per", "su", "sul", "sulla", "che", "a", "al",
               "alla", "in", "nel", "nella", "con", "da", "dal", "dalla", "of", "for", "about", "on", "to", "that",
               "which", "in", "into", "with", "from"}
NOT_TEXT = re.compile(r"^(?:il tasto|i tasti|la combinazione|the key|the keys|a key)\b", re.I)
QUOTED = re.compile(r'^"([^"]+)"$|^\'([^\']+)\'$')
HAS_QUOTE = re.compile(r'"|(?:^|\s)\'[^\']+\'(?=$|[\s.,!?;:])')


def _num(word: str) -> int:
    word = word.lower()
    return int(word) if word.isdigit() else NUMBERS.get(word, 0)


# --------------------------------------------------------------------------- #
# The sentence, cleaned
# --------------------------------------------------------------------------- #

def _normalise(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("`", "'").replace("´", "'")
    for mark in "“”«»„":
        text = text.replace(mark, '"')
    return text


def _strip_start(text: str) -> tuple[str, bool]:
    """(the sentence without its polite opener, whether it asked: "puoi ...", "can you ...")."""
    asked = False
    while True:
        found = POLITE_START.match(text) or ASKING_START.match(text)
        if not found:
            return text, asked
        asked = asked or bool(ASKING_START.match(text))
        text = text[found.end():].lstrip()


def _unquote(text: str) -> str | None:
    found = QUOTED.match(text.strip())
    return (found.group(1) or found.group(2)) if found else None


def _dictation(text: str) -> Command | None | bool:
    """A dictation's command; None: a dictation verb that is not dictation here (none); False: no dictation verb."""
    found = DICTATION.match(text)
    if not found:
        return False
    verb, rest = found.group("verb").lower(), found.group("rest")
    lang = "it" if verb in ("scrivi", "scrivere", "digita", "digitare", "inserisci", "inserire") else "en"
    rest = rest.strip()
    if NOT_TEXT.match(rest):
        return None
    marked = False
    if rest.startswith(":"):
        rest, marked = rest[1:].strip(), True
    elif TEXT_MARKERS.match(rest):
        rest, marked = rest[TEXT_MARKERS.match(rest).end():].strip(), True
        if rest.startswith(":"):
            rest = rest[1:].strip()
        elif rest and rest.split()[0].lower().strip(",") in CONNECTIVES:      # "il testo della mail": compose it
            return None
    quoted_end = re.match(r'^("[^"]+"|\'[^\']+\')(?:,?\s+(?:per favore|please|grazie|thanks))?[.!]?$', rest, re.I)
    inner = _unquote(quoted_end.group(1)) if quoted_end else None
    if inner is not None:
        return Command("type", lang, text=inner) if inner.strip() else None
    if '"' in rest:                                                         # quoted words and more: not sure
        return None
    if not (marked or verb in ALWAYS_DICTATION):
        return None                                                         # "scrivi una mail a ...": the model's
    if verb in ALWAYS_DICTATION and rest and rest.split()[0].lower() in CONNECTIVES:
        return None
    if not rest.strip() or len(rest) > MAX_TEXT:
        return None
    return Command("type", lang, text=rest)


# --------------------------------------------------------------------------- #
# Scrolling and repeats
# --------------------------------------------------------------------------- #

DIRECTIONS = [
    ("it", "down", r"in basso|verso il basso|in giù|in giu|giù|giu|sotto|di sotto|più giù|piu giu|più in basso"),
    ("it", "up", r"in alto|verso l'alto|in su|su|sopra|di sopra|più su|piu su|più in alto"),
    ("it", "right", r"a destra|verso destra|sulla destra|verso la destra"),
    ("it", "left", r"a sinistra|verso sinistra|sulla sinistra|verso la sinistra"),
    ("en", "down", r"down|downwards|downward"), ("en", "up", r"up|upwards|upward"),
    ("en", "right", r"right|to the right"), ("en", "left", r"left|to the left")]
AMOUNTS = [("it", SCROLL_SMALL, r"un po'|un po|un pò|un pochino|un poco|poco|di poco|leggermente|appena"),
           ("it", SCROLL_LARGE, r"molto|tanto|parecchio|di molto|tantissimo|un sacco"),
           ("en", SCROLL_SMALL, r"a bit|a little|a little bit|slightly|a tad"),
           ("en", SCROLL_LARGE, r"a lot|far|way|a long way")]
COUNTS = [("it", rf"di {NUM}(?: (?:righe|scatti|tacche|volte|passi))?|{NUM} volte"),
          ("en", rf"by {NUM}(?: (?:lines|steps|notches))?|{NUM} (?:times|lines|steps|notches)")]
SCROLL_VERBS = [("it", r"scorri|scorrere|scrolla|scrollare|fai scorrere"), ("en", r"scroll")]
SCROLL_OBJECT = r"(?:la pagina|il contenuto|la finestra|questa pagina|the page|the window|this page)"
DIRECTIONAL = [("it", "down", r"scendi|scendere|vai giù|vai giu|vai in basso|vai più giù|più giù|piu giu|più in basso"),
               ("it", "up", r"sali|salire|vai su|vai in alto|vai più su|più su|piu su|più in alto")]
AGAIN = [("it", 1.0, r"ancora|di nuovo|ancora una volta|un'altra volta|ripeti|rifallo|rifai|ancora di più"),
         ("it", 0.5, r"ancora un po'|ancora un po|ancora un pò|ancora un pochino|ancora un poco|un altro po'|"
                     r"un altro po|un altro pochino|ancora poco"),
         ("en", 1.0, r"again|once more|one more time|do it again|repeat|repeat that|same again"),
         ("en", 0.5, r"a bit more|a little more|a little bit more|a tad more|bit more|a little further|"
                     r"a bit further")]


def _direction(words: str) -> tuple[str, str] | None:
    for lang, direction, pattern in DIRECTIONS:
        if re.fullmatch(pattern, words, re.I):
            return lang, direction
    return None


def _amount(words: str) -> int:
    for _lang, clicks, pattern in AMOUNTS:
        if re.fullmatch(pattern, words, re.I):
            return clicks
    for _lang, pattern in COUNTS:
        found = re.fullmatch(pattern, words, re.I)
        if found:
            value = _num(next(group for group in found.groups() if group))
            return value if 1 <= value <= MAX_SCROLL else -1
    return 0


def _without_object(words: str) -> str:
    """"la pagina in basso" -> "in basso"; "down the page" -> "down"."""
    return re.sub(rf"^{SCROLL_OBJECT}\s+|\s+{SCROLL_OBJECT}$", "", words.strip(), flags=re.I).strip()


def _direction_and_amount(rest: str) -> tuple[str, int] | None:
    """"in basso", "in basso un po'", "un po' in basso", "giù di 3": (direction, steps) or None."""
    rest = _without_object(rest)
    found = _direction(rest)
    if found:
        return found[1], SCROLL_DEFAULT
    words = rest.split()
    for cut in range(1, len(words)):
        head, tail = " ".join(words[:cut]), " ".join(words[cut:])
        for direction_words, amount_words in ((head, tail), (tail, head)):
            found = _direction(_without_object(direction_words))
            clicks = _amount(amount_words)
            if found and clicks > 0:
                return found[1], clicks
    return None


def _again(words: str) -> tuple[str, float] | None:
    for lang, fraction, pattern in AGAIN:
        if re.fullmatch(pattern, words, re.I):
            return lang, fraction
    return None


def _scroll(text: str) -> Command | None:
    for lang, verbs in SCROLL_VERBS:
        found = re.fullmatch(rf"(?:{verbs})(?: (?P<rest>.+))?", text, re.I)
        if not found:
            continue
        rest = (found.group("rest") or "").strip()
        if not rest:
            return None                                              # "scorri": which way?
        again = _again(rest)
        if again:
            return Command("repeat", lang, fraction=again[1], scroll_only=True)
        for words, fraction in ((r"ancora|di nuovo|again|more|further", 1.0), (r"ancora un po'?|a bit more|a little more",
                                                                              0.5)):
            moved = re.fullmatch(rf"(?P<dir>.+?) (?:{words})|(?:{words}) (?P<dir2>.+)", rest, re.I)
            if moved:
                direction = _direction(moved.group("dir") or moved.group("dir2"))
                if direction:
                    return Command("repeat", lang, direction=direction[1], fraction=fraction, scroll_only=True)
        parsed = _direction_and_amount(rest)
        return Command("scroll", lang, direction=parsed[0], clicks=parsed[1]) if parsed else None
    for lang, direction, verbs in DIRECTIONAL:
        found = re.fullmatch(rf"(?:{verbs})(?: (?P<rest>.+))?", text, re.I)
        if found:
            rest = (found.group("rest") or "").strip()
            clicks = _amount(rest) if rest else SCROLL_DEFAULT
            return Command("scroll", lang, direction=direction, clicks=clicks) if clicks > 0 else None
    again = _again(text)
    if again:
        return Command("repeat", again[0], fraction=again[1])
    found = re.fullmatch(r"(?:ancora|di nuovo) (?P<dir>.+)", text, re.I)
    if found and _direction(found.group("dir")):
        return Command("repeat", "it", direction=_direction(found.group("dir"))[1], fraction=1.0, scroll_only=True)
    return None


# --------------------------------------------------------------------------- #
# Keys, tabs, zoom, find, back / forward / reload
# --------------------------------------------------------------------------- #

KEY_PHRASES = {"barra spaziatrice": "space", "barra spazio": "space", "space bar": "space", "freccia in su": "Up",
               "freccia su": "Up", "freccia in alto": "Up", "freccia in giù": "Down", "freccia giù": "Down",
               "freccia giu": "Down", "freccia in basso": "Down", "freccia a sinistra": "Left",
               "freccia sinistra": "Left", "freccia a destra": "Right", "freccia destra": "Right",
               "up arrow": "Up", "arrow up": "Up", "down arrow": "Down", "arrow down": "Down", "left arrow": "Left",
               "arrow left": "Left", "right arrow": "Right", "arrow right": "Right", "pagina giù": "Page_Down",
               "pagina giu": "Page_Down", "pagina su": "Page_Up", "page down": "Page_Down", "page up": "Page_Up",
               "tasto windows": "super", "back space": "BackSpace"}
KEY_NAMES = {"invio": "Return", "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
             "tab": "Tab", "tabulazione": "Tab", "tabulatore": "Tab", "spazio": "space", "space": "space",
             "spacebar": "space", "canc": "Delete", "cancella": "Delete", "delete": "Delete", "del": "Delete",
             "elimina": "Delete", "backspace": "BackSpace", "up": "Up", "down": "Down", "left": "Left",
             "right": "Right", "su": "Up", "giù": "Down", "giu": "Down", "sinistra": "Left", "destra": "Right",
             "home": "Home", "inizio": "Home", "end": "End", "fine": "End", "pgup": "Page_Up", "pageup": "Page_Up",
             "pgdn": "Page_Down", "pagedown": "Page_Down", "ins": "Insert", "insert": "Insert", "menu": "Menu",
             "più": "plus", "piu": "plus", "plus": "plus", "meno": "minus", "minus": "minus", "zero": "0"}
MODIFIER_NAMES = {"ctrl": "ctrl", "control": "ctrl", "controllo": "ctrl", "ctl": "ctrl", "alt": "alt",
                  "shift": "shift", "maiusc": "shift", "maiuscolo": "shift", "maiuscole": "shift", "super": "super",
                  "win": "super", "windows": "super", "meta": "super", "cmd": "super", "command": "super"}
MODIFIER_ORDER = ("ctrl", "alt", "shift", "super")
PRESS = [("it", r"premi|premere|schiaccia|schiacciare|pigia|pigiare"), ("en", r"press|hit|push|tap")]
PRESS_OBJECTS = (r"(?:il tasto |i tasti |la combinazione |la scorciatoia |la scorciatoia da tastiera |the key |"
                 r"the keys |the shortcut |the combination |key |keys )?")


def _combo(words: str) -> str | None:
    """"ctrl+shift+t", "control shift t", "ctrl e c", "alt f4", "invio" -> xdotool keys; None: not one combination."""
    words = words.lower().strip()
    for phrase in sorted(KEY_PHRASES, key=len, reverse=True):
        words = re.sub(rf"(?<![\w]){re.escape(phrase)}(?![\w])", f" @{KEY_PHRASES[phrase]} ", words)
    tokens = [token for token in re.split(r"[\s+]+|(?<=\w)-(?=\w)", words) if token]
    tokens = [token for index, token in enumerate(tokens)
              if not (token in ("e", "and", "con", "with") and 0 < index < len(tokens) - 1)]
    modifiers: list[str] = []
    key = ""
    for index, token in enumerate(tokens):
        if token.startswith("@"):
            name = token[1:]
        elif token in MODIFIER_NAMES and index < len(tokens) - 1:
            name = MODIFIER_NAMES[token]
        elif token in KEY_NAMES:
            name = KEY_NAMES[token]
        elif re.fullmatch(r"f([1-9]|1[0-2])", token):
            name = token.upper()
        elif re.fullmatch(r"[a-z0-9]", token):
            name = token
        elif token in NUMBERS and NUMBERS[token] <= 9:
            name = str(NUMBERS[token])
        else:
            return None
        if name in MODIFIER_ORDER:
            if key or name in modifiers:
                return None                                          # a modifier after the key, or twice
            modifiers.append(name)
        elif key:
            return None                                              # two keys: not one combination
        else:
            key = name
    if not key:
        return None
    return "+".join([name for name in MODIFIER_ORDER if name in modifiers] + [key])


TAB = r"(?:scheda|tab|linguetta)"
VERBS: list[tuple[str, str, str]] = [
    # (lang, verb, the whole sentence)
    ("it", "new_tab", rf"(?:apri |aprire )?(?:una )?nuova {TAB}|(?:apri|aprire) (?:una|un) {TAB}(?: nuova)?"),
    ("en", "new_tab", r"(?:open )?(?:a )?new tab|open a tab"),
    ("it", "close_tab", rf"(?:chiudi|chiudere) (?:la |questa |il |questo )?{TAB}(?: corrente| attuale)?"),
    ("en", "close_tab", r"close (?:the |this )?(?:current )?tab"),
    ("it", "next_tab", rf"(?:(?:vai|passa|torna) (?:alla|nella|al) )?(?:{TAB} (?:successiva|seguente|dopo|successivo)|"
                       rf"prossima {TAB}|prossimo tab)"),
    ("en", "next_tab", r"(?:(?:go|switch) to )?(?:the )?next tab"),
    ("it", "previous_tab", rf"(?:(?:vai|passa|torna) (?:alla|nella|al) )?{TAB} (?:precedente|prima)"),
    ("en", "previous_tab", r"(?:(?:go|switch|go back) to )?(?:the )?(?:previous|prev) tab"),
    ("it", "reopen_tab", rf"(?:riapri|riaprire) (?:la |l'ultima |il |l'ultimo )?{TAB}(?: chius[ao])?"),
    ("en", "reopen_tab", r"reopen (?:the )?(?:last )?(?:closed )?tab"),
    ("it", "zoom_in", r"zoom (?:avanti|più|piu)|(?:aumenta|aumentare) (?:lo )?zoom|"
                      r"(?:ingrandisci|ingrandire) (?:il testo|la pagina|il contenuto|lo zoom)"),
    ("en", "zoom_in", r"zoom in|(?:increase|raise) (?:the )?zoom"),
    ("it", "zoom_out", r"zoom (?:indietro|meno)|(?:riduci|ridurre|diminuisci|diminuire) (?:lo )?zoom|"
                       r"(?:rimpicciolisci|rimpicciolire)(?: il testo| la pagina| il contenuto)?"),
    ("en", "zoom_out", r"zoom out|(?:decrease|reduce|lower) (?:the )?zoom"),
    ("it", "zoom_reset", r"(?:ripristina|azzera|resetta|reimposta) (?:lo )?zoom|zoom (?:normale|originale|al 100 ?%|"
                         r"100 ?%|al 100 per cento)|dimensione (?:normale|reale|originale)"),
    ("en", "zoom_reset", r"reset (?:the )?zoom|zoom (?:to )?100 ?%|zoom (?:to )?100 percent|actual size|"
                         r"(?:normal|default) zoom"),
    ("it", "find", r"(?:cerca|trova|cercare|trovare) (?:nella|in|in questa) pagina|"
                   r"(?:apri|mostra) (?:la )?(?:barra (?:di ricerca|trova)|ricerca) (?:nella|in) pagina|barra trova"),
    ("en", "find", r"find (?:in|on) (?:the |this )?page|(?:open |show )?(?:the )?find bar|"
                   r"search (?:in|on) (?:the |this )?page"),
    ("it", "back", r"(?:torna|tornare|vai|va|andare) indietro(?: di una pagina)?|indietro|"
                   r"(?:torna|tornare|vai) alla pagina precedente|pagina precedente|(?:una )?pagina indietro"),
    ("en", "back", r"(?:go )?back(?: (?:a|one) page)?|(?:go to )?(?:the )?previous page"),
    ("it", "forward", r"(?:torna|tornare) avanti|(?:vai |va )?avanti di una pagina|(?:una )?pagina avanti"),
    ("en", "forward", r"go forward(?: (?:a|one) page)?|forward (?:a|one) page"),
    ("it", "reload", r"(?:ricarica|ricaricare)(?: la pagina| la scheda| questa pagina)?|"
                     r"(?:aggiorna|aggiornare) (?:la pagina|la scheda|questa pagina)"),
    ("en", "reload", r"(?:reload|refresh)(?: the page| this page| the tab)?"),
]
TAB_NUMBER = [("it", rf"(?:(?:vai|passa|torna) (?:alla|nella|al) )?{TAB} (?:numero |n\. ?)?{NUM}"),
              ("en", rf"(?:(?:go|switch) to )?tab (?:number )?{NUM}")]


def _keys(text: str) -> Command | None:
    for lang, verbs in PRESS:
        found = re.fullmatch(rf"(?:{verbs}) {PRESS_OBJECTS}(?P<combo>.+)", text, re.I)
        if found:
            keys = _combo(found.group("combo"))
            return Command("key", lang, keys=keys) if keys else None
    for lang, verb, pattern in VERBS:
        if re.fullmatch(pattern, text, re.I):
            return Command("key", lang, keys=VERB_KEYS[verb], verb=verb)
    for lang, pattern in TAB_NUMBER:
        found = re.fullmatch(pattern, text, re.I)
        if found:
            number = _num(found.group(1))
            return Command("key", lang, keys=f"ctrl+{number}", verb="tab_n", number=number) if 1 <= number <= 9 \
                else None
    return None


# --------------------------------------------------------------------------- #
# Clicks at the pointer
# --------------------------------------------------------------------------- #

HERE = r"(?: qui| qua| lì| li| là| la| here| there| it)?"
CLICKS = [("it", "left", 2, rf"(?:fai |fare )?(?:un )?doppio (?:clic|click|clik){HERE}|"
                            rf"(?:clicca|cliccare) due volte{HERE}"),
          ("it", "right", 1, rf"(?:(?:fai |fare )?(?:un )?(?:clic|click)|clicca|cliccare) (?:col |con il )?"
                             rf"(?:tasto )?destro{HERE}|(?:fai )?tasto destro{HERE}"),
          ("it", "middle", 1, rf"(?:(?:fai |fare )?(?:un )?(?:clic|click)|clicca|cliccare) (?:col |con il )?"
                              rf"(?:tasto )?centrale{HERE}"),
          ("it", "left", 1, rf"(?:fai|fare) (?:un )?(?:clic|click|clik){HERE}|clic{HERE}|clicca{HERE}|cliccare{HERE}"),
          ("en", "left", 2, rf"double[- ]?click{HERE}"),
          ("en", "right", 1, rf"right[- ]?click{HERE}"),
          ("en", "middle", 1, rf"middle[- ]?click{HERE}"),
          ("en", "left", 1, rf"(?:left[- ]?)?click{HERE}")]


def _click(text: str) -> Command | None:
    for lang, button, count, pattern in CLICKS:
        if re.fullmatch(pattern, text, re.I):
            return Command("click", lang, button=button, count=count)
    return None


# --------------------------------------------------------------------------- #
# Opening an app, a folder, a site
# --------------------------------------------------------------------------- #

DOMAIN = re.compile(r"^(?:https?://)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?::\d{1,5})?(?:/\S*)?$",
                    re.I)
ARTICLES = re.compile(r"^(?:il |lo |la |l'|i |gli |le |the |a |an |my |mia |mio |la mia |il mio )", re.I)
OPENS = [
    ("it", "folder", r"(?:apri|aprire|mostra|mostrami) (?:la )?cartella (?P<x>.+)"),
    ("en", "folder", r"open (?:the |my )?folder (?P<x>.+)|open (?:the |my )?(?P<y>.+?) folder"),
    ("it", "site", r"(?:apri|aprire) (?:il )?sito(?: web)? (?P<x>.+)|(?:vai|andare) (?:su|a|al sito|sul sito) (?P<y>.+)"),
    ("en", "site", r"open (?:the )?(?:site|website|web page) (?P<x>.+)|(?:go to|visit|navigate to|browse to) (?P<y>.+)"),
    ("it", "app", r"(?:apri|aprire) (?:l'app|l'applicazione|il programma|l'applicativo) (?P<x>.+)|"
                  r"(?:avvia|avviare|lancia|lanciare|esegui|eseguire) (?:l'app |l'applicazione |il programma )?(?P<y>.+)"),
    ("en", "app", r"open (?:the )?(?:app|application|program) (?P<x>.+)|(?:launch|start) (?:the )?(?:app |"
                  r"application |program )?(?P<y>.+)"),
    ("it", "", r"(?:apri|aprire) (?P<x>.+)"),
    ("en", "", r"open (?P<x>.+)"),
]
NOT_OPENED = re.compile(r"^(?:il |un |una |the |a )?(?:file|documento|document|mail|email|e-mail|messaggio|message|"
                        r"chat|conversazione|link|collegamento|scheda|tab|nuova|new)\b", re.I)


def _open(text: str) -> Command | None:
    for lang, kind, pattern in OPENS:
        found = re.fullmatch(pattern, text, re.I)
        if not found:
            continue
        target = (found.groupdict().get("x") or found.groupdict().get("y") or "").strip()
        if NOT_OPENED.match(target) or len(target.split()) > 5 or '"' in target:
            return None
        site = bool(DOMAIN.match(target))
        if kind == "site" and not site:
            return None                                              # "vai su youtube": an address is needed
        if site and kind in ("", "site"):
            return Command("open", lang, target=target, open_as="site")
        if site:
            return None
        while ARTICLES.match(target):
            target = target[ARTICLES.match(target).end():].strip()
        return Command("open", lang, target=target, open_as=kind) if target else None
    return None


# --------------------------------------------------------------------------- #
# The whole sentence
# --------------------------------------------------------------------------- #

def _negated(text: str) -> bool:
    words = set(re.findall(r"[a-zà-ÿ']+", text.lower()))
    return bool(words & NEGATIONS) or "do not" in text.lower() or "n't " in f"{text.lower()} "


def parse(text: str) -> Command | None:
    """The one desktop command these words name, or None (the turn goes to the model). Never guesses."""
    if not isinstance(text, str):
        return None
    clean, asked = _strip_start(_normalise(text).strip())
    dictated = _dictation(clean)
    if dictated is not False:
        return dictated
    if "\n" in clean or len(clean) > 200:
        return None
    clean = " ".join(clean.split())
    if HAS_QUOTE.search(clean):
        return None                                                  # quoted words are mentioned, not ordered
    while True:
        trimmed = POLITE_END.sub("", clean).rstrip(" .!…")
        if trimmed == clean:
            break
        clean = trimmed
    if clean.endswith("?"):
        if not asked:
            return None                                              # a question, not an order
        clean = clean[:-1].rstrip()
        trimmed = POLITE_END.sub("", clean).rstrip(" .!…")
        clean = trimmed
    if not clean or _negated(clean):
        return None
    for rule in (_scroll, _keys, _click, _open):
        command = rule(clean)
        if command is not None:
            return command
    return None


def is_browser(app: str) -> bool:
    return bool(BROWSERS.search((app or "").lower()))


def resolve(command: Command | None, moment: Moment) -> Command | None:
    """The command for this moment: browser keys only in a known browser, a repeat only of a recent command."""
    if command is None:
        return None
    if command.browser_only and not is_browser(moment.app):
        return None
    if command.kind != "repeat":
        return command
    last = moment.last if moment.last is not None and 0 <= moment.now - moment.last_at <= REPEAT_S else None
    if command.direction:
        clicks = last.clicks if last is not None and last.kind == "scroll" else SCROLL_DEFAULT
        if command.fraction < 1:
            clicks = max(1, (clicks + 1) // 2)
        return Command("scroll", command.lang, direction=command.direction, clicks=clicks)
    if last is None:
        return None
    if last.kind == "scroll":
        clicks = last.clicks if command.fraction >= 1 else max(1, (last.clicks + 1) // 2)
        return replace(last, clicks=clicks, lang=command.lang)
    if command.fraction >= 1 and not command.scroll_only and last.kind == "key" and last.verb in REPEATABLE \
            and not (last.browser_only and not is_browser(moment.app)):
        return replace(last, lang=command.lang)
    return None


def interpret(text: str, moment: Moment = Moment()) -> Command | None:
    return resolve(parse(text), moment)
