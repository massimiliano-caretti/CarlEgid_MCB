"""
Does a command line or a piece of code reach the Internet? For the WEB button (net_block.py, net_attempts.py): while a
user keeps it red, a program his work starts is refused BEFORE it runs when its command line goes online, and code run
for the model that calls the network is reported with where it was going.

  command(argv)        None when the command stays on this computer, else a Use: why (the program, the operation) and
                       the Internet addresses it names. Looks through the sandbox wrappers (bwrap ... -- cmd), the
                       simple ones (env, nice, timeout...), `sh -c "script"` (every command of the script) and
                       `python -c` / `node -e` code.
  code(text)           None when the code makes no network call, else a Use: the calls (requests.post, urlopen,
                       fetch, socket.connect...) and the Internet addresses written in it.
  destinations(text)   the Internet addresses written in a text (URLs, an IP with a port), local ones left out.
A program is "online" by what it is (curl, wget, ssh, yt-dlp...), by its operation (git push, pip install, ollama
pull...) or when a program that reads URLs (ffmpeg, yt-dlp...) is given one; a URL only written somewhere (a commit
message, a comment) does not count. Addresses of this computer and of the home network never count
(net_activity.is_local). Nothing of the engine is imported here (engine.core stays at the bottom).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import PurePath
from urllib.parse import urlsplit

from engine.core.platform.net_activity import is_local


@dataclass
class Use:
    reason: str
    destinations: list[str] = field(default_factory=list)


URL = re.compile(r"\b(?:https?|ftps?|wss?|ssh|git|sftp|rsync|smb|telnet)://[^\s'\"<>()\[\]{}|`\\,;]+", re.IGNORECASE)
IP_PORT = re.compile(r"[\"'(]\s*((?:\d{1,3}\.){3}\d{1,3})\s*[\"']?\s*[,:]\s*(\d{1,5})")
REMOTE_PATH = re.compile(r"^(?:[\w.+-]+@)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+):")
SEPARATORS = {";", "&&", "||", "|", "&", "|&", ";;", "(", ")"}

# Programs that go online by what they are (unless every address they are given is local)
ONLINE = {"curl", "wget", "ssh", "scp", "sftp", "ftp", "lftp", "telnet", "nc", "ncat", "netcat", "socat", "aria2c",
          "axel", "yt-dlp", "youtube-dl", "rsync", "http", "https", "xh", "httpie", "mosh", "gallery-dl", "spotdl",
          "transmission-cli", "ipfs", "rclone", "gsutil", "aws", "az", "gcloud", "s3cmd", "smbclient"}
# Programs that go online for some operations: the operations
OPERATIONS = {
    "git": {"clone", "fetch", "pull", "push", "ls-remote", "send-email", "request-pull"},
    "pip": {"install", "download", "wheel", "index", "search"}, "pip3": {"install", "download", "wheel", "index"},
    "uv": {"add", "sync", "lock", "pip", "tool", "run", "venv"}, "pipx": {"install", "run", "upgrade", "inject"},
    "conda": {"install", "create", "update", "upgrade", "search"}, "mamba": {"install", "create", "update", "search"},
    "micromamba": {"install", "create", "update"}, "poetry": {"add", "install", "update", "lock", "publish"},
    "npm": {"install", "i", "add", "ci", "update", "publish", "view", "info", "exec", "create", "init"},
    "pnpm": {"install", "i", "add", "update", "dlx", "publish"}, "yarn": {"add", "install", "upgrade", "dlx", "publish"},
    "bun": {"add", "install", "x"}, "cargo": {"install", "add", "fetch", "update", "publish", "search"},
    "go": {"get", "install", "download"}, "gem": {"install", "update", "push", "fetch"},
    "apt": {"install", "update", "upgrade", "download"}, "apt-get": {"install", "update", "upgrade", "download"},
    "dnf": {"install", "update", "upgrade", "download"}, "brew": {"install", "update", "upgrade", "fetch"},
    "ollama": {"pull", "push", "signin"}, "docker": {"pull", "push", "login", "search"},
    "podman": {"pull", "push", "login", "search"}, "huggingface-cli": {"download", "upload", "login"},
    "hf": {"download", "upload", "login"}, "gh": {"api", "pr", "issue", "repo", "release", "auth", "gist", "run"},
}
ALWAYS_ONLINE = {"npx", "pnpx", "bunx", "uvx"}          # run a package, downloading it first
OFFLINE_FLAGS = {"--offline", "--no-index", "--frozen-offline", "--prefer-offline"}
URL_READERS = {"ffmpeg", "ffprobe", "ffplay", "mpv", "vlc", "cvlc", "mplayer", "gst-launch-1.0", "convert", "magick",
               "streamlink", "sox", "pdftotext", "xdg-open", "open", "chromium", "chromium-browser", "google-chrome",
               "firefox", "lynx", "w3m", "links", "pandoc", "wkhtmltopdf", "git"}
SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "fish"}
CODE_RUNNERS = {"python", "python3", "pypy3", "node", "nodejs", "deno", "perl", "ruby", "php", "Rscript", "julia"}
SIMPLE_WRAPPERS = {"env", "nice", "ionice", "timeout", "stdbuf", "nohup", "setsid", "time", "xvfb-run", "taskset",
                   "chrt", "sudo", "doas", "exec", "command", "builtin", "unbuffer", "script"}
SANDBOX_WRAPPERS = ("bwrap", "firejail", "unshare", "systemd-run", "flatpak-spawn", "proot", "nsjail")

# The network calls of code (Python, JavaScript, R, Julia, PowerShell); the label is what the alert shows
CALLS = [(label, re.compile(pattern)) for label, pattern in (
    ("requests", r"\brequests\.(?:get|post|put|patch|delete|head|options|request|Session)\b"),
    ("urllib", r"\burlopen\s*\(|\burllib\.request\b|\burllib3\.(?:PoolManager|request)\b|\burlretrieve\s*\("),
    ("http.client", r"\bHTTPS?Connection\s*\("),
    ("httpx", r"\bhttpx\.(?:get|post|put|patch|delete|head|stream|request|Client|AsyncClient)\b"),
    ("aiohttp", r"\baiohttp\.(?:ClientSession|request)\b"),
    ("socket", r"\bsocket\.create_connection\s*\(|\.connect(?:_ex)?\s*\(\s*\(|\bsocket\.(?:socket|getaddrinfo|gethostbyname)\s*\("),
    ("smtplib", r"\bsmtplib\.SMTP(?:_SSL)?\b"), ("ftplib", r"\bftplib\.FTP\b"), ("paramiko", r"\bparamiko\.\w+"),
    ("websocket", r"\bwebsockets?\.(?:connect|create_connection|WebSocketApp)\b|\bnew\s+WebSocket\s*\("),
    ("pycurl", r"\bpycurl\.Curl\b"), ("telnetlib", r"\btelnetlib\.Telnet\b"), ("xmlrpc", r"\bxmlrpc\.client\b"),
    ("dns", r"\bdns\.resolver\b"), ("fetch", r"(?<![\w.])fetch\s*\(\s*[`'\"]"), ("XMLHttpRequest", r"\bXMLHttpRequest\b"),
    ("axios", r"\baxios(?:\.(?:get|post|put|patch|delete|request|create))?\s*\("),
    ("node http", r"\bhttps?\.(?:get|request)\s*\(|\bnet\.(?:connect|createConnection)\s*\("),
    ("sendBeacon", r"\bsendBeacon\s*\("), ("R download", r"\bdownload\.file\s*\(|\bhttr2?::|\bcurl::|\burl\s*\(\s*[\"']http"),
    ("Julia HTTP", r"\bHTTP\.(?:get|post|put|request)\s*\(|\bDownloads\.download\s*\("),
    ("PowerShell", r"\bInvoke-(?:WebRequest|RestMethod)\b"),
    ("download program", r"(?:subprocess\.\w+|os\.system|os\.popen|execSync|spawnSync|exec)\s*\([^)]{0,200}\b(?:curl|wget|ssh|scp|nc)\b"),
)]


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def destinations(text: str) -> list[str]:
    """The Internet addresses written in a text: URLs whose host is not local, and IP:port pairs; at most 20."""
    found: list[str] = []
    for match in URL.finditer(text or ""):
        url = match.group(0).rstrip(".")
        host = host_of(url)
        if host and not is_local(host) and url not in found:
            found.append(url)
    for match in IP_PORT.finditer(text or ""):
        address = f"{match.group(1)}:{match.group(2)}"
        if not is_local(match.group(1)) and address not in found:
            found.append(address)
    return found[:20]


def code(text: str) -> Use | None:
    """The network calls of a piece of code, with the Internet addresses it writes; None when there is none."""
    if not text:
        return None
    labels = [label for label, pattern in CALLS if pattern.search(text)]
    shell = _script(text, depth=1) if not labels and ("\n" in text or " " in text) else None
    if not labels and shell is None:
        return None
    where = destinations(text)
    if labels:
        reason = f"code that calls the network ({', '.join(labels[:6])})"
    else:
        reason = shell.reason
        where = list(dict.fromkeys([*shell.destinations, *where]))
    return Use(reason, where)


def _words(script: str) -> list[str]:
    lexer = shlex.shlex(script.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:                                    # an unclosed quote: the plain words
        return script.split()


def _segments(words: list[str]) -> list[list[str]]:
    segments, current = [], []
    for word in words:
        if word in SEPARATORS:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(word)
    if current:
        segments.append(current)
    return segments


def _script(script: str, depth: int) -> Use | None:
    for segment in _segments(_words(script)):
        use = _segment(segment, depth)
        if use is not None:
            return use
    return None


def _name(word: str) -> str:
    return PurePath(word).name if word else ""


def _strip_wrappers(words: list[str]) -> list[str]:
    """The command inside the sandbox and simple wrappers: bwrap ... -- cmd, env A=1 nice -n 5 timeout 9 cmd."""
    first = _name(words[0]) if words else ""
    if any(wrapper in first for wrapper in SANDBOX_WRAPPERS) and "--" in words:
        words = words[words.index("--") + 1:]
    index = 0
    while index < len(words) and _name(words[index]) in SIMPLE_WRAPPERS:
        index += 1
        while index < len(words) and (words[index].startswith("-") or "=" in words[index]
                                      or re.fullmatch(r"[\d.]+[smhd]?", words[index])):
            index += 1
    while index < len(words) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[index]):   # VAR=value cmd
        index += 1
    rest = words[index:]
    if index and rest and any(wrapper in _name(rest[0]) for wrapper in SANDBOX_WRAPPERS):
        return _strip_wrappers(rest)
    return rest


def _operands(words: list[str]) -> list[str]:
    """The words after the program that are not options (and not the value of a few common options)."""
    operands, skip = [], False
    for word in words:
        if skip:
            skip = False
            continue
        if word in ("-C", "-c", "--git-dir", "--work-tree", "-n", "--name", "-p", "--prefix"):
            skip = True
            continue
        if not word.startswith("-"):
            operands.append(word)
    return operands


def _segment(words: list[str], depth: int) -> Use | None:
    words = _strip_wrappers(words)
    if not words:
        return None
    program, arguments = _name(words[0]), words[1:]
    text = " ".join(arguments)
    if program in SHELLS:
        for index, word in enumerate(arguments):
            if re.fullmatch(r"-[a-z]*c[a-z]*", word) and index + 1 < len(arguments) and depth < 4:
                return _script(arguments[index + 1], depth + 1)
        return None
    if program in CODE_RUNNERS or re.fullmatch(r"python3(?:\.\d+)?", program):
        if "-m" in arguments:                             # python -m pip install ...
            module = arguments[arguments.index("-m") + 1:] if arguments.index("-m") + 1 < len(arguments) else []
            if module:
                return _segment(module, depth)
        for index, word in enumerate(arguments):
            if word in ("-c", "-e", "--eval", "-E") and index + 1 < len(arguments):
                return code(arguments[index + 1])
        return None
    where = destinations(text)
    remote = [match.group(1) for word in arguments if (match := REMOTE_PATH.match(word)) and not is_local(match.group(1))]
    urls = URL.findall(text)
    all_local = bool(urls) and not where and not remote
    if program in ONLINE:
        if all_local:
            return None
        hosts = [word for word in _operands(arguments) if program in {"ssh", "mosh", "telnet", "nc", "ncat", "netcat"}
                 and not is_local(word.split("@")[-1].split(":")[0])][:1]
        return Use(f"{program} goes online", list(dict.fromkeys([*where, *remote, *hosts])))
    if program in ALWAYS_ONLINE:
        return Use(f"{program} downloads the package it runs", where)
    operations = OPERATIONS.get(program)
    if operations:
        operands = _operands(arguments)
        operation = operands[0] if operands else ""
        if operation in operations and not OFFLINE_FLAGS & set(arguments) and not all_local:
            return Use(f"{program} {operation} goes online", list(dict.fromkeys([*where, *remote])))
    if program in URL_READERS and (where or remote) and program != "git":
        return Use(f"{program} is given an Internet address", list(dict.fromkeys([*where, *remote])))
    return None


def command(argv) -> Use | None:
    """Does this command line go online? (module docstring) argv: a list of words, or one shell command line."""
    if isinstance(argv, (str, bytes)):
        script = argv.decode(errors="replace") if isinstance(argv, bytes) else argv
        return _script(script, depth=1)
    words = [word.decode(errors="replace") if isinstance(word, bytes) else str(word) for word in (argv or [])]
    return _segment(words, depth=1) if words else None


__all__ = ["Use", "code", "command", "destinations", "host_of"]
