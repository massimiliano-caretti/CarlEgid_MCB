"""The multilingual data of the mandate check (SEC-16a): reply verbs, mail header names, folder aliases, startup files."""

from __future__ import annotations

import re

# --------------------------------------------------------------------------- #
# "Reply to this message": the sender of a message read in the chat is a mandated recipient
# --------------------------------------------------------------------------- #

# The interface languages' verbs (and nouns) of a reply, as the user writes them
REPLY_WORDS = re.compile(
    r"\b(?:reply|replies|replying|respond|answer\s+(?:him|her|them|the\s+(?:mail|e-?mail|message|sender))"
    r"|rispond\w*|replica|replicare"                                         # it
    r"|r[ée]pond\w*|r[ée]ponse"                                              # fr
    r"|respond\w*|responde\w*|contesta\w*|respuesta"                         # es / pt
    r"|antwort\w*|beantwort\w*"                                              # de
    r"|antwoord\w*|beantwoord\w*"                                            # nl
    r"|odpowi\w*|odpowied\w*"                                                # pl
    r"|svara\w*|svar\b"                                                      # sv
    r"|răspun\w*|raspun\w*"                                                  # ro
    r"|odpov\w*|válasz\w*|valasz\w*"                                         # cs / hu
    r"|απάντ\w*|απαντ\w*"                                                    # el
    r"|ответ\w*|відпов\w*)"                                                  # ru / uk
    r"|回复|回覆|答复|返信|返事|답장|회신",                                         # zh / ja / ko (no word boundaries)
    re.IGNORECASE)

# Header lines of a message read by a mail tool that name its sender (who a reply goes to)
FROM_HEADERS = ("from", "reply-to", "sender", "da", "mittente", "de", "expéditeur", "remitente", "von", "absender",
                "van", "afzender", "od", "nadawca", "från", "avsändare", "expeditor", "odesílatel", "feladó",
                "από", "от", "відправник", "发件人", "差出人", "보낸 사람")
FROM_LINE = re.compile(r"^\s*(?:" + "|".join(re.escape(word) for word in FROM_HEADERS) + r")\s*:", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# Folders the user names by their everyday name in any interface language
# --------------------------------------------------------------------------- #

FOLDER_ALIASES: tuple[frozenset[str], ...] = tuple(frozenset(group) for group in (
    {"documents", "documenti", "documentos", "dokumente", "documenten", "dokumenty", "dokument", "documente",
     "dokumentumok", "έγγραφα", "документы", "документи", "文档", "ドキュメント", "문서"},
    {"desktop", "scrivania", "bureau", "escritorio", "área de trabalho", "schreibtisch", "bureaublad", "pulpit",
     "skrivbord", "plocha", "asztal", "επιφάνεια εργασίας", "рабочий стол", "стільниця", "桌面", "デスクトップ",
     "바탕 화면"},
    {"downloads", "scaricati", "download", "téléchargements", "descargas", "transferências", "pobrane", "hämtade",
     "descărcări", "stažené", "letöltések", "λήψεις", "загрузки", "завантаження", "下载", "ダウンロード", "다운로드"},
    {"pictures", "immagini", "images", "imágenes", "imagens", "bilder", "afbeeldingen", "obrazy", "obrázky", "imagini",
     "képek", "εικόνες", "изображения", "зображення", "图片", "ピクチャ", "사진"},
    {"music", "musica", "musique", "música", "musik", "muziek", "muzyka", "hudba", "muzică", "zene", "μουσική",
     "музыка", "музика", "音乐", "ミュージック", "음악"},
    {"videos", "video", "vidéos", "vídeos", "filmy", "videók", "βίντεο", "видео", "відео", "视频", "ビデオ", "비디오"},
))


def folder_names(word: str) -> frozenset[str]:
    """Every everyday name of the folder `word` names ({word} itself when it is no common folder)."""
    lowered = word.lower()
    return next((group for group in FOLDER_ALIASES if lowered in group), frozenset({lowered}))


# --------------------------------------------------------------------------- #
# Files that run something at the next log-in, shell or connection: a write there always needs the user's word
# --------------------------------------------------------------------------- #

STARTUP_PATH = re.compile(
    r"(?:^|/)\.(?:bashrc|bash_profile|bash_login|bash_logout|profile|zshrc|zprofile|zshenv|zlogin|kshrc|cshrc|tcshrc"
    r"|xinitrc|xprofile|xsession|xsessionrc|pam_environment|gitconfig|npmrc|pypirc|netrc|vimrc|tmux\.conf)$"
    r"|(?:^|/)\.config/(?:autostart|systemd/user|environment\.d|fish|plasma-workspace/env)(?:/|$)"
    r"|(?:^|/)\.ssh/|(?:^|/)\.local/share/applications/|(?:^|/)\.git/hooks/|(?:^|/)Library/LaunchAgents/"
    r"|(?:^|/)(?:cron\.d|crontabs?|anacrontab)(?:/|$)|^/etc/|^/usr/|^/var/spool/cron/"
    r"|/Start Menu/Programs/Startup/", re.IGNORECASE)
# Files that grant permissions, add hooks or MCP servers, run commands or instruct the assistant (SR26-15): a write to
# one always needs the user's word, also inside the project. A project's CarlEgid.md only when its rules change
# (the agent side compares its permissions / hooks), so ordinary note edits ask nothing.
SELF_CONFIG_PATH = re.compile(
    r"(?:^|/)\.claude/(?:settings(?:\.local)?\.json$|hooks(?:/|$))|(?:^|/)\.?mcp\.json$|(?:^|/)\.vscode/tasks\.json$"
    r"|(?:^|/)\.envrc$|(?:^|/)\.carlegid/CarlEgid\.md$|(?:^|/)memories/INSTRUCTIONS\.md$"
    r"|(?:^|/)config/settings\.local\.ya?ml$", re.IGNORECASE)
SELF_CONFIG_NAME = re.compile(r"(?:^|[/\\\s'\"])(?:\.claude[/\\]|\.?mcp\.json|\.vscode[/\\]tasks\.json|\.envrc|carlegid\.md"
                              r"|instructions\.md|settings\.local\.ya?ml)", re.IGNORECASE)
RULES_FILE = re.compile(r"(?:^|/)CarlEgid\.md$", re.IGNORECASE)
