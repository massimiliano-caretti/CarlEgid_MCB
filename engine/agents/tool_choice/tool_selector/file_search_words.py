"""The words of a search for a FILE or a FOLDER by name, anywhere on the computer (find_files). Multilingual user-input
data, matched on the lower-cased request; keywords.py puts KEYWORD_TOOLS in its table.

Without them, outside coding mode find_files was reachable only through find_tools, whose ranking answers "locate file"
with locate_me and "cerca un file" with write_file / read_file: on 2026-12-28 a model with no way to look for a plugin
listed the whole home folder and gave up. The search verb must meet a file / folder / project word; reading or writing a
named file stays read_file / write_file, and text INSIDE the files stays search_code (find_files' own description)."""

from __future__ import annotations

_FIND = (r"(?:cerc\w*|trov\w*|individu\w*|rintracci\w*|search\w*|find|look(?:ing)? for|locate|cherch\w*|trouv\w*|"
         r"busc\w*|encontr\w*|procur\w*|such\w*|find\w*|ищ\w*|найд\w*|поиск|找|搜索|探[すし]|検索)")
_FILE = (r"(?:\bfiles?\b|\bcartell\w*|\bfolders?\b|\bdirector(?:y|ies)\b|dossiers?|carpetas?|pastas?|archivos?|"
         r"arquivos?|verzeichnis\w*|ordner\w*|папк\w*|файл\w*|文件夹?|フォルダ|ファイル)")
_WHERE = (r"(?:dov(?:'?[eè]|e (?:si trova|sta|stanno))|where (?:is|are)|wo (?:ist|sind)|o[uù] (?:est|sont)|"
          r"d[oó]nde est[aá]n?)")
_PLACE = r"(?:\bfiles?\b|\bcartell\w*|\bfolders?\b|\bplugin\w*|\bprogett\w*|\bprojects?\b|\bproyectos?\b)"
# Japanese and Chinese put the verb after its object ("ファイルを検索" = file + search)
_AFTER = r"(?:ファイル|フォルダ|文件夹?)[^\s]{0,6}(?:検索|探[すし]|を?さが[すし]|找|搜索)"
FILE_SEARCH = (rf"{_FIND}.{{0,40}}{_FILE}|{_WHERE}.{{0,40}}{_PLACE}|{_AFTER}|"
               r"per nome del file|by file ?name|\bglob\b|\bwildcard\b|\bfind_files\b")
KEYWORD_TOOLS = [(FILE_SEARCH, ("find_files",))]
