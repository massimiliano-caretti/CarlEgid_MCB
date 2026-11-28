"""What in an answer hands a step to the user (a command to run, an obligation), and the requests."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    pass

from engine.memory.user_actions.store import MAX_TITLE, _normalized


# --------------------------------------------------------------------------- #
# Detection of hand-offs in the final answer (no model call)
# --------------------------------------------------------------------------- #
# Multilingual user-facing data: phrases with which an answer hands an action over to the user, in the nine interface
# languages. Lower-cased text; keep the equivalents of every language together.

SHELL_LANGUAGES = {"", "bash", "sh", "shell", "console", "zsh", "terminal", "shellsession", "fish", "powershell", "ps",
                   "ps1", "pwsh", "cmd", "bat", "batch"}
SHELL_STARTS = ("sudo", "apt", "apt-get", "snap", "flatpak", "dnf", "yum", "pacman", "zypper", "brew", "pip", "pip3",
                "pipx", "conda", "mamba", "npm", "npx", "yarn", "pnpm", "systemctl", "service", "chmod", "chown",
                "./", "bash", "sh", "curl", "wget", "git", "docker", "podman", "ollama", "export", "cd", "mkdir",
                "make", "cargo", "go", "winget", "choco", "scoop", "reboot", "loginctl", "usermod", "ln", "cp", "mv",
                "rm", "scripts/", "python", "python3", "uv", "nvidia-smi", "ufw", "kill", "killall", "setx", "set")

HANDOFF_PATTERNS = [
    # English
    r"\b(run|execute|type|paste|enter|launch)\b[^.\n]{0,40}\b(command|commands|following|this|these|it)\b",
    r"\byou(?:'ll| will)? (?:need|have) to\b", r"\byou must\b", r"\b(?:please|you should|you can now|now) (?:run|execute|install)\b",
    r"\b(?:in|from|open) (?:a|the|your) terminal\b", r"\bon your (?:computer|machine|side)\b",
    # Italian
    r"\b(?:lancia|esegui|digita|incolla|avvia|installa|apri un terminale)\b",
    r"\b(?:devi|dovrai|dovresti|ti basta|ti serve|occorre|bisogna) (?:\w+ )?(?:eseguire|lanciare|installare|digitare|avviare|incollare|dare)\b",
    r"\b(?:nel|dal|in un|da) terminale\b",
    # French
    r"\b(?:exécutez|lancez|tapez|collez|installez|exécute|lance|tape|installe)\b",
    r"\b(?:vous devez|tu dois|il faut) (?:\w+ )?(?:exécuter|lancer|installer|taper)\b", r"\bdans (?:un|le) terminal\b",
    # Spanish
    r"\b(?:ejecuta|ejecute|lanza|escribe|pega|instala|instale)\b",
    r"\b(?:debes|tienes que|necesitas|deberás|hay que) (?:\w+ )?(?:ejecutar|instalar|lanzar|escribir)\b",
    r"\ben (?:una|la) terminal\b",
    # German
    r"\b(?:führe|führen sie|starte|starten sie|tippe|gib|installiere|installieren sie)\b",
    r"\b(?:du musst|sie müssen|musst du|müssen sie)\b", r"\bim terminal\b",
    # Portuguese
    r"\b(?:rode|digite|cole|instale)\b", r"\b(?:você precisa|precisa|tem que|deve|terá que) (?:\w+ )?(?:executar|rodar|instalar)\b",
    r"\bno terminal\b",
    # Russian
    r"(?:выполните|запустите|введите|установите|выполни|запусти|установи)",
    r"(?:вам нужно|нужно|необходимо|надо) (?:\w+ )?(?:выполнить|запустить|установить)", r"в терминале",
    # Chinese
    r"(?:请运行|请执行|运行以下|执行以下|运行这个|执行这个|运行下面|执行下面|请安装|你需要运行|你需要执行|你需要安装|在终端)",
    # Japanese
    r"(?:実行してください|インストールしてください|次のコマンド|以下のコマンド|ターミナルで|実行する必要)",
]
HANDOFF = re.compile("|".join(f"(?:{p})" for p in HANDOFF_PATTERNS))

# Hand-offs without a command (sign in, a physical action, a decision): an obligation of the USER and a marker that
# CarlEgid cannot do it (manually / yourself / I can't / password / physical)
OBLIGATION = re.compile(
    r"\byou(?:'ll| will)? (?:need|have) to\b|\byou must\b|\b(?:devi|dovrai)\b|\b(?:vous devez|tu dois)\b|"
    r"\b(?:debes|tienes que|deberás)\b|\b(?:du musst|sie müssen)\b|\b(?:você precisa|você tem que|você deve)\b|"
    r"(?:вам нужно|вам необходимо|вам надо)|你需要|必要があります")
NOT_DELEGABLE = re.compile(
    r"\bmanually\b|\byourself\b|\bi (?:can't|cannot|can not|am not able to)\b|\bphysically\b|\byour password\b|"
    r"\ba mano\b|\bmanualmente\b|\b(?:tu stesso|da solo|di persona)\b|\bnon (?:posso|riesco)\b|\bla tua password\b|"
    r"\bvous-même\b|\bje ne peux pas\b|\btú mismo\b|\bno puedo\b|\bselbst\b|\bich kann nicht\b|\bvocê mesmo\b|"
    r"\bnão posso\b|самостоятельно|вручную|я не могу|手动|我无法|我不能|手動で|ご自身で|できません")

CODE_BLOCK = re.compile(r"```[ \t]*([\w+-]*)[^\n]*\n(.*?)```", re.S)
INLINE_SUDO = re.compile(r"`(sudo [^`\n]{2,300})`")
SENTENCE_END = re.compile(r"(?<=[.!?。！？])\s+")


def _command_lines(body: str) -> list[str]:
    lines = []
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("$ "):                     # shell prompt copied with the command
            line = line[2:].strip()
        if not line or line.startswith(("#", "//")):
            continue
        lines.append(line)
    return lines


def _looks_like_shell(lines: list[str]) -> bool:
    if not lines:
        return False
    first = lines[0].split()[0].lower() if lines[0].split() else ""
    return any(first == start or (start.endswith("/") and first.startswith(start)) for start in SHELL_STARTS) or \
        first.startswith(("./", "/", "~/"))


def _has_sudo(lines: list[str]) -> bool:
    return any(re.search(r"(^|[;&|]\s*)sudo\s", line) for line in lines)


def _context_before(text: str, start: int, previous_end: int) -> str:
    """The sentence(s) right before a code block (at most ~300 characters, not crossing the previous block)."""
    window = text[max(previous_end, start - 300):start].strip()
    paragraphs = [p for p in re.split(r"\n\s*\n", window) if p.strip()]
    return paragraphs[-1].strip() if paragraphs else ""


def _title_from(command: str) -> str:
    """The command itself is the clearest title in any language (the sentence before it goes in the details)."""
    first = command.splitlines()[0] if command else ""
    more = len(command.splitlines()) > 1
    title = first if len(first) <= 120 else first[:119] + "…"
    return title + (" …" if more and len(title) < MAX_TITLE - 2 else "")


def detect_handoffs(text: str) -> list[dict]:
    """
    Actions the answer hands over to the user: [{title, command, details, sudo}]. Strict on purpose (no false
    positives on ordinary answers): a shell command block (or inline `sudo ...`) introduced by an imperative hand-off,
    any sudo command block, or an explicit "you need to ... yourself / I can't" sentence.
    """
    text = str(text or "")
    if not text.strip():
        return []
    found: list[dict] = []
    seen: set[str] = set()
    previous_end = 0
    for match in CODE_BLOCK.finditer(text):
        language, body = match.group(1).lower(), match.group(2)
        context = _context_before(text, match.start(), previous_end)
        previous_end = match.end()
        if language not in SHELL_LANGUAGES:
            continue
        lines = _command_lines(body)
        if not lines or len(lines) > 12 or not _looks_like_shell(lines):
            continue
        sudo = _has_sudo(lines)
        if not sudo and not HANDOFF.search(context.lower()):
            continue
        command = "\n".join(lines)
        key = _normalized(command)
        if key in seen:
            continue
        seen.add(key)
        found.append({"title": _title_from(command), "command": command, "details": context[:400], "sudo": sudo})
    for match in INLINE_SUDO.finditer(CODE_BLOCK.sub(" ", text)):
        command = match.group(1).strip()
        key = _normalized(command)
        if key in seen:
            continue
        seen.add(key)
        found.append({"title": _title_from(command), "command": command, "details": "", "sudo": True})
    if not found:
        prose = CODE_BLOCK.sub(" ", text)
        for sentence in SENTENCE_END.split(prose):
            lowered = sentence.lower()
            if OBLIGATION.search(lowered) and NOT_DELEGABLE.search(lowered) and 15 <= len(sentence.strip()) <= 400:
                title = sentence.strip(" *-\n")[:MAX_TITLE]
                if _normalized(title) not in seen:
                    seen.add(_normalized(title))
                    found.append({"title": title, "command": "", "details": "", "sudo": False})
                if len(found) >= 3:
                    break
    return found[:5]


# The user asks to be reminded / to keep it in the list -> the item is created directly (no proposal)
REMIND_REQUEST = re.compile(
    r"ricordamelo|ricordamel[ae]|ricordami(?: tu)? di (?:farlo|eseguir|lanciar|installar|far)|segnamelo|segnatelo|"
    r"aggiungil[oa] (?:alla|alle|nella|tra le) (?:mia |mie )?(?:lista|cose da fare|da fare)|mettil[oa] (?:in|nella) lista|"
    r"\bremind me\b(?! (?:at|on|in|tomorrow|tonight|every)\b)|add (?:it|this|that|them) to my (?:to-?do|list)|"
    r"put (?:it|this|that|them) on my (?:to-?do )?list|keep (?:it|this|that) on my list|"
    r"rappelle-(?:le-)?moi|ajoute(?:-le)? à ma liste|recuérdamelo|recuérdame(?:lo)?|añádelo a mi lista|"
    r"erinnere mich(?: daran)?|setz(?:e)? es auf meine liste|lembre-me|me lembre|adicione à minha lista|"
    r"напомни(?:те)?(?: мне)?|добавь в (?:мой )?список|提醒我|加到我的待办|リマインドして|思い出させて|やることリストに")

# "What's left for me to do?" -> the whole open list goes in the note of the turn
TODO_QUESTION = re.compile(
    r"cosa (?:devo|dovrei|mi resta da|mi rimane da|rimane da|resta da|c'è da) fare|cosa mi (?:resta|rimane)|"
    r"cose da fare|da fare per me|la mia lista|i miei (?:compiti|promemoria)|"
    r"what(?:'s| is) left\b|what do i (?:still )?(?:need|have) to do|my to-?do|anything (?:left|pending) for me|"
    r"what (?:else )?(?:do|should) i (?:still )?do\b|pending (?:tasks|actions|items)|"
    r"qu'est-ce que je dois faire|que dois-je faire|ce qu'il me reste|reste à faire|ma liste de tâches|"
    r"qué (?:me queda|tengo que hacer|debo hacer)|tareas pendientes|mi lista de tareas|"
    r"was (?:muss ich|bleibt|steht noch)|was ist noch offen|meine to-?do|"
    r"o que (?:falta|me falta|preciso fazer|tenho que fazer|devo fazer)|minhas pendências|"
    r"что (?:мне )?(?:осталось|нужно сделать|надо сделать)|мой список дел|"
    r"我(?:还|需要|要)做什么|待办|还剩什么|何をすれば|やること|残っているタスク|todoリスト")


def is_remind_request(text: str) -> bool:
    return bool(REMIND_REQUEST.search(str(text or "").lower()))


def is_todo_question(text: str) -> bool:
    return bool(TODO_QUESTION.search(str(text or "").lower()))
