"""
The words the rule compiler (compiler.py) reads, as data: markers of "never / always / every time / without asking",
the verbs of writing, reading and running, the folder nouns, the programs and subcommands of a command, the languages
of the files a check reads. Patterns run on folded text (lower case, no accents: generalise.fold), so "perché" and
"perche" are one word. A new phrasing or language is a line here, never a branch of the compiler.
"""

from __future__ import annotations

import re

from engine.memory.rule_hooks.spec import PY_DOCSTRINGS, PY_TYPE_HINTS


def _any(*patterns: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{pattern})" for pattern in patterns))


# --------------------------------------------------------------------------- #
# Polarity: never / without asking / always / every time
# --------------------------------------------------------------------------- #

NEVER = _any(
    r"\bnever\b", r"\bdon'?t\b", r"\bdo not\b", r"\bdoes not\b", r"\bmust ?n[o']?t\b", r"\bshould ?n[o']?t\b",
    r"\bavoid\b", r"\bstop\b", r"\bno more\b", r"\bnot\b", r"\bforbidden\b",
    r"\bmai\b", r"\bnon\b", r"\bevita(re)?\b", r"\bsmetti(la)?\b", r"\bvietato\b", r"\bniente\b",
    r"\bnunca\b", r"\bjamais\b", r"\bne\b.{0,40}\bpas\b", r"\bnie(mals)?\b", r"\bnicht\b", r"\bkein(e|en)?\b",
    r"\bnao\b",
)

ASK_FIRST = _any(
    r"\bwithout (first )?(asking|checking with|telling)\b", r"\bwithout (my|your|the user'?s?) "
    r"(ok|okay|permission|approval|consent|confirmation|go)\b", r"\bwithout (permission|confirmation|approval)\b",
    r"\bunless i (say|approve|confirm|agree|ask)\b", r"\bask (me )?(first|before|for (permission|confirmation))\b",
    r"\bask (my )?permission\b", r"\bcheck with me (first|before)\b",
    r"\bsenza (prima )?(chiedere|chiedermelo|chiedermi|chiederlo|domandar\w*|avvisarmi|avvertirmi|permesso|conferma)\b",
    r"\bsenza (il )?(mio )?(ok|permesso|consenso|via libera)\b",
    r"\bchiedi(mi|melo)? (sempre )?(prima|il permesso|conferma)\b",
    r"\bprima (chiedi(mi|melo)?|domandami)\b", r"\bse non (te lo dico|lo dico) io\b",
    r"\bsin (preguntar(me)?|(mi )?permiso)\b", r"\bpreguntame (antes|primero)\b",
    r"\bsans (me )?demander\b", r"\bsans (mon )?(accord|autorisation|permission)\b", r"\bdemande-moi (avant|d'abord)\b",
    r"\bohne (zu )?(fragen|nachzufragen)\b", r"\bohne meine (erlaubnis|zustimmung)\b", r"\bfrag mich (vorher|zuerst)\b",
    r"\bsem (me )?(perguntar|pedir)\b", r"\bsem (a )?minha (permissao|autorizacao)\b",
)

ALWAYS = _any(
    r"\balways\b", r"\bevery\b", r"\beach\b", r"\bwhenever\b", r"\bmust\b", r"\ball\b",
    r"\bsempre\b", r"\bogni\b", r"\bciascun[ao]?\b", r"\btutt[ei]\b", r"\bdeve\b", r"\bdevono\b", r"\bdevi\b",
    r"\bsiempre\b", r"\bcada\b", r"\btoujours\b", r"\bchaque\b", r"\bimmer\b", r"\bjede[snmr]?\b", r"\btoda\b",
)

EVERY_TIME = _any(
    r"\bevery time\b", r"\beach time\b", r"\bwhenever\b", r"\bafter (every|each|any)\b", r"\bany time\b",
    r"\bogni volta\b", r"\btutte le volte\b", r"\bdopo (ogni|aver|ciascun)\b", r"\bquando\b",
    r"\bcada vez que\b", r"\bdespues de (cada|que)\b", r"\bchaque fois\b", r"\bapres (chaque|avoir)\b",
    r"\bjedes mal\b", r"\bimmer wenn\b", r"\bnach (jeder|jedem)\b", r"\bsempre que\b", r"\btoda vez que\b",
)

# "Don't forget to..." is an "always" ("non dimenticare di lanciare i test")
DOUBLE_NEGATIVE = _any(
    r"\b(don'?t|do not|never) forget( to)?\b", r"\bnon (dimenticar\w*|scordar\w*)( mai)?( di)?\b",
    r"\bno olvides( de)?\b",
    r"\bn'oublie (jamais |pas )?(de )?\b", r"\bvergiss (nie|nicht)\b", r"\bnao (se )?esque\w+( de)?\b",
)

BEFORE_FINISH = _any(
    r"\bbefore (you )?(finish|finishing|answer|answering|reply|replying|hand|handing|close|closing|deliver|"
    r"delivering|say (it'?s|you'?re) done|declar\w+ done)\b", r"\bat the end of (the|each|every) (task|turn)\b",
    r"\bprima di (finire|rispondere|chiudere|consegnare|dire che hai finito|dichiarare)\b", r"\balla fine\b",
    r"\bantes de (terminar|responder|entregar)\b", r"\bavant de (finir|terminer|repondre|livrer)\b",
    r"\bbevor du (fertig|antwortest|abgibst)\b", r"\bantes de (terminar|responder|entregar)\b",
)


# --------------------------------------------------------------------------- #
# Verbs and nouns of what is watched
# --------------------------------------------------------------------------- #

RUN_VERB = _any(
    r"\b(run|runs|execute|executes|launch|launches|start)\b", r"\b(esegui|eseguire|lancia|lanciare|avvia|avviare|"
    r"runna|fai girare|fai partire)\b", r"\b(ejecuta|ejecutar|lanza|lanzar)\b", r"\b(lance|lancer|execute|executer)\b",
    r"\b(fuhre|fuhr|starte|starten)\b", r"\b(rode|rodar|execute|executar)\b",
)

EDIT_VERB = _any(
    r"\b(create|creates|creating|write|writes|writing|edit|edits|editing|modify|modifies|change|changes|save|saves|"
    r"touch|touches|update|updates|overwrite|delete|deletes|remove|removes|put|add)\b",
    r"\b(crei|crea|creare|scrivi|scrive|scrivere|modifichi|modifica|modificare|cambi|cambia|cambiare|salvi|salva|"
    r"salvare|tocchi|tocca|toccare|aggiorni|aggiorna|aggiornare|sovrascrivi\w*|cancell\w+|elimin\w+|metti|mettere|"
    r"aggiungi|aggiungere)\b",
    r"\b(crees|crear|escribas|escribir|modifiques|modificar|cambies|guardes|guardar|toques|tocar|borr\w+)\b",
    r"\b(crees|creer|ecris|ecrire|modifies|modifier|changes|enregistre\w*|touche\w*|supprim\w+)\b",
    r"\b(erstell\w*|schreib\w*|bearbeit\w*|ander\w*|speicher\w*|losch\w*)\b",
    r"\b(criar|crie|escrever|escreva|modificar|modifique|alterar|altere|salvar|salve|apagar|apague)\b",
)

READ_VERB = _any(
    r"\b(read|reads|reading|open|opens|look (at|into|inside)|list|browse)\b",
    r"\b(leggi|leggere|apri|aprire|guarda|guardare|elenca|elencare|sbirciare)\b", r"\b(leer|leas|abrir|abras)\b",
    r"\b(lire|lis|ouvrir|ouvre)\b", r"\b(lesen|lies|offne\w*)\b", r"\b(ler|leia|abrir|abra)\b",
)

FOLDER_NOUN = _any(
    r"\b(folder|folders|directory|directories|dir|path)\b", r"\b(cartella|cartelle|directory|percorso)\b",
    r"\b(carpeta|carpetas|directorio)\b", r"\b(dossier|dossiers|repertoire)\b", r"\b(ordner|verzeichnis)\b",
    r"\b(pasta|pastas|diretorio)\b",
)

WEB = _any(
    r"\b(search|look up|browse|go)\b.{0,25}\b(web|online|internet)\b", r"\b(web|internet|online) (search|searches)\b",
    r"\b(cerca\w*|ricerca\w*|naviga\w*|andare|vai)\b.{0,25}\b(web|online|internet|in rete|google)\b",
    r"\b(buscar|busques|navegar)\b.{0,25}\b(web|internet|en linea)\b",
    r"\b(chercher|cherche|naviguer)\b.{0,25}\b(web|internet|en ligne)\b", r"\b(suchen|such)\b.{0,25}\b(web|internet)\b",
)
WEB_RULES = ("WebSearch", "WebFetch")

# Words that answer or write text (a rule about them stays a sentence: only the model can follow it)
ABOUT_ANSWERS = _any(
    r"\b(answer|answers|reply|replies|respond|tone|style|emoji\w*|language|english|italian|formal|informal|polite|"
    r"short|brief|long|explain|summar\w+|bullet\w*|markdown|greet\w*)\b",
    r"\b(rispondi|risposta|risposte|rispondere|tono|stile|lingua|italiano|inglese|formale|breve|brevi|lungo|lunghe|"
    r"spiega\w*|riassum\w+|elenchi|saluti|dammi del|del tu|del lei)\b",
    r"\b(responde\w*|respuesta|tono|idioma|reponds|reponse|ton|langue|antworte\w*|sprache|ton|resposta|idioma)\b",
)


# --------------------------------------------------------------------------- #
# Commands: programs, their subcommands, verbs that name one
# --------------------------------------------------------------------------- #

# Programs recognised without quotes (an English verb such as "make", "go" or "kill" only inside quotes)
PROGRAMS = frozenset("""
git gh npm npx yarn pnpm pip pip3 pipx uv conda mamba poetry python python3 node deno bun cargo rustc cmake docker
podman kubectl helm terraform ansible ssh scp rsync curl wget rm rmdir mv cp chmod chown sudo su apt apt-get dnf yum
pacman brew snap flatpak systemctl pkill killall shutdown reboot dd mkfs fdisk pytest ruff black mypy eslint prettier
tsc jest vitest mvn gradle dotnet composer gem bundle rake ollama twine
""".split())

# Words that may follow a program as its subcommand (anything else ends the command)
SUBCOMMANDS = frozenset("""
push pull fetch commit reset rebase merge checkout switch clean stash tag branch clone add amend revert cherry-pick
install uninstall remove update upgrade publish upload run build test deploy prune system volume image images
container compose exec start stop restart delete apply destroy init login logout force
""".split())

# A bare verb that names a command when no program is written ("never push without asking")
VERB_COMMANDS = (
    (re.compile(r"\b(push|pushare|pushes|pushing|pusha\w*|hacer push|faire un push)\b"), ("git", "push")),
    (re.compile(r"\b(commit|commits|committare|committa\w*|commitear)\b"), ("git", "commit")),
    (re.compile(r"\bforce[- ]push\w*\b"), ("git", "push", "--force")),
)

# A verb that adds its subcommand to a program written without one ("never install packages with pip")
VERB_SUBCOMMANDS = (
    (re.compile(r"\b(install\w*|instal\w+)\b"), "install"),
    (re.compile(r"\b(publish\w*|pubblic\w+|publica\w*|publie\w*|veroffentlich\w*)\b"), "publish"),
    (re.compile(r"\b(push\w*)\b"), "push"),
    (re.compile(r"\b(commit\w*)\b"), "commit"),
    (re.compile(r"\b(uninstall\w*|disinstall\w*|desinstal\w+)\b"), "uninstall"),
)
# Programs whose subcommand a verb may name
SUBCOMMAND_PROGRAMS = frozenset("git npm yarn pnpm pip pip3 pipx uv conda mamba poetry cargo gem brew apt apt-get dnf "
                                "snap flatpak twine".split())

# Words that end a command written without quotes
COMMAND_STOP = frozenset("""
without senza unless se in on to into from for with and or then also please sin sans ohne sem e o y et und ou oder
commands command comandi comando comandos commande befehl befehle
""".split())


# --------------------------------------------------------------------------- #
# Files a check reads: languages and what a check verifies
# --------------------------------------------------------------------------- #

LANGUAGES = (
    (re.compile(r"\bpython\b|\.py\b|\bpy files?\b"), "*.py"),
    (re.compile(r"\btypescript\b|\.tsx?\b"), "*.ts, *.tsx"),
    (re.compile(r"\bjavascript\b|\.m?js\b|\bjs\b"), "*.js, *.mjs, *.cjs"),
    (re.compile(r"\brust\b|\.rs\b"), "*.rs"),
    (re.compile(r"\bjava\b|\.java\b"), "*.java"),
    (re.compile(r"\bgolang\b|\.go\b"), "*.go"),
    (re.compile(r"\b(c\+\+|cpp)\b|\.cpp\b"), "*.cpp, *.hpp, *.cc, *.h"),
    (re.compile(r"\b(shell|bash) script\w*\b|\.sh\b"), "*.sh"),
    (re.compile(r"\bhtml\b"), "*.html"),
    (re.compile(r"\bcss\b"), "*.css"),
    (re.compile(r"\bmarkdown\b|\.md\b"), "*.md"),
    (re.compile(r"\byaml\b|\.ya?ml\b"), "*.yaml, *.yml"),
)
CODE = re.compile(r"\b(code|codice|codigo|sources?|sorgent\w+)\b")
CODE_FILES = "*.py, *.js, *.mjs, *.ts, *.tsx, *.rs, *.go, *.java, *.c, *.cpp, *.h, *.sh, *.rb, *.php"
FILE_NOUN = re.compile(r"\b(files?|file|archivos?|fichiers?|dateien?|arquivos?|script\w*|modul\w+)\b")

# check name -> what in the rule names it (Python checks read every function's definition)
CHECKS = (
    (PY_TYPE_HINTS, re.compile(r"\btype[- ]?hints?\b|\b(type )?annotations?\b|\bannotazion\w+\b|\btipi\b|\btipizza\w*"
                                 r"|\banotaciones de tipo\b|\btyp\w*hinweise?\b")),
    (PY_DOCSTRINGS, re.compile(r"\bdocstrings?\b|\bdoc[- ]string\w*\b")),
)

# Quoted parts of the user's words (their exact text: a command, a folder, a word not to write); a single quote only
# between spaces, never an apostrophe ("d'ora", "l'utente")
QUOTED = re.compile(r"`([^`\n]{1,160})`|\"([^\"\n]{1,160})\"|“([^”\n]{1,160})”|«([^»\n]{1,160})»"
                    r"|(?:(?<=\s)|^)'([^'\n]{2,160})'(?=[\s.,;:!?)]|$)")
