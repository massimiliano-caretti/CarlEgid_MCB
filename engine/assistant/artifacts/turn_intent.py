"""
An artifact asked for by name (docs/ARTIFACTS.md §6; the owner, 2026-11-15: artifacts must work with the LOCAL model
"as in Claude"). Measured live with qwen3.5:9b: asked for "un artefatto foglio di calcolo" it ran run_python four
times and wrote an .xlsx; asked for "un artefatto documento" it wrote the Markdown in the chat. So, deterministic
first, for a turn whose message names an artifact (keywords.ARTIFACT_INTENT), never a coding turn:

    intent = for_turn(user_text, coding, attachments)   # None unless the message names an artifact
    tools  = with_tools(services, tools, intent)        # artifact_publish offered; the code / file tools left out
                                                        # unless the request computes on given data
    note   = turn_note(intent)                          # the kind guessed from the words, the ONE call to make

The kind is guessed from the words of the message in the 8 interface languages (KIND_WORDS, in priority order: the
first kind with a word in the message wins; "dati" / "data" alone mean a dashboard only when nothing else matched).
No kind found: the note names the call without a kind. The composer's "Artifact" choice (a kind picked for the
message, ChatBody.artifact_kind) makes the turn an artifact turn of THAT kind without guessing, also in a turn the
words alone would leave alone (never in a plan turn). The fallback after the turn (answer_fallback.py) reads the
same intent. Turns that do not name an artifact never reach this module: their tools and prompt stay byte-identical.
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.tool_choice.tool_selector.keywords import ARTIFACT_INTENT, ARTIFACT_RIVALS
from engine.assistant.factual_requests import about_news
from engine.core.service_views import ToolCatalogue

MAX_NOTE_CHARS = 760                      # 600 before the pictures line (a deck asked "con immagini")

# (kind, words): lower-cased text; the order is the priority (a "diagramma di flusso" is mermaid before a chart)
KIND_WORDS: tuple[tuple[str, re.Pattern], ...] = tuple((kind, re.compile(words)) for kind, words in (
    ("infographic", r"infografic|infographi|infograf[ií]a|инфограф|信息图|インフォグラフィック"),
    ("document", r"letter[ae] di presentazione|cover letter|lettre de (motivation|présentation)|carta de presentaci|"
                 r"carta de apresentaç|anschreiben|bewerbungsschreiben|сопроводительн\w* письм|求职信|カバーレター"),
    # the three kinds of 2026-12-14 (wave 2), before react ("the code map of my app") and mermaid ("an animated
    # diagram"): only their own names ("una mappa del progetto con le fasi" stays nothing, a "riassunto" a document)
    ("projectmap", r"mapp[ae] del codice|mapp[ae] (del|della|di una?|dell')\s?(repo|repository|codebase|code ?base)\b|"
                   r"mapp[ae] dei moduli|mapp[ae] delle dipendenze|grafo (delle dipendenze|dei moduli)|code ?maps?\b|"
                   r"codebase maps?|(?<!mind )(?<!concept )maps? of (the|my|this|our|a) (code|codebase|repo|repository)\b|"
                   r"repo(sitory)? maps?|"
                   r"dependency (map|graph)|module (map|graph)|carte (du|de mon) code|carte des (modules|dépendances)|"
                   r"graphe des dépendances|mapa del código|mapa de (módulos|dependencias)|grafo de dependencias|"
                   r"mapa do código|mapa (de|dos) (módulos|dependências)|code-?karte|karte des codes|"
                   r"abhängigkeitsgraph|modulkarte|codekaart|kaart van de code|afhankelijkheidsgraaf|mapa kodu|"
                   r"mapa modułów|graf zależności|harta codului|harta modulelor|graful dependențelor|mapa kódu|"
                   r"mapa modulů|graf závislostí|kódtérkép|a kód térképe|függőségi gráf|kodkarta|karta över koden|"
                   r"beroendegraf|χάρτ\w* (του )?κώδικα|γράφημα εξαρτήσεων|карт\w* (кода|коду|модулей|модулів)|"
                   r"граф (зависимостей|залежностей)|代码地图|代码结构图|依赖图|コードマップ|依存関係図|依存グラフ|"
                   r"코드 ?맵|코드 지도|의존성 그래프"),
    ("audiosummary", r"riassunt[oi] audio|sintesi audio|riassunt[oi] (parlat|vocal|da ascoltare)|audio ?riassunt|"
                     r"audio ?summar|spoken summar|audio recap|audio overview|résumé (audio|parlé|oral)|"
                     r"resumen (en |de )?audio|resumen hablado|resumo (em |de )?áudio|resumo falado|"
                     r"audio-?zusammenfassung|gesprochene zusammenfassung|audio-?samenvatting|gesproken samenvatting|"
                     r"(streszczenie|podsumowanie) audio|audio ?podsumowanie|rezumat (audio|vorbit)|"
                     r"(zvukov|mluven)\w* shrnutí|audio ?shrnutí|(hangos|audio) ?összefoglal|ljudsammanfattning|"
                     r"talad sammanfattning|ηχητικ\w* περίληψ|аудио-?резюме|аудиопересказ|"
                     r"озвученн\w* (резюме|пересказ|конспект)|аудіо-?резюме|аудіо-?підсумок|音频摘要|语音摘要|"
                     r"音频总结|音声要約|音声サマリー|音声での要約|오디오 요약|음성 요약"),
    ("explainer", r"spiegazion[ei] animat|animazion[ei] (che spiega|esplicativ|didattic)|(schem|diagramm)[ai] animat|"
                  r"spieg\w*\b.{0,40}con un'animazione|animated (explan|explain|diagram)|explainer anim|"
                  r"(an|with an) animation (that|to) explain|explain\w* (it |this |that )?with an animation|"
                  r"explication animée|schéma animé|"
                  r"animation explicative|explicación animada|diagrama animado|animación explicativa|"
                  r"explicação animada|animação explicativa|animierte (erklärung|grafik)|erklär-?animation|"
                  r"animiertes diagramm|geanimeerde uitleg|uitleganimatie|geanimeerd diagram|animowan\w* "
                  r"(wyjaśnieni|diagram|schemat)|animacj\w* wyjaśniając|explica[țt]i[ea] animat|diagram[aă] animat|"
                  r"animovan\w* (vysvětlení|diagram|schéma)|animált (magyarázat|ábra)|animerad förklaring|"
                  r"animerat diagram|κινούμεν\w* (εξήγηση|διάγραμμα)|анимированн\w* (объяснени|схем|диаграмм)|"
                  r"объясняющ\w* анимац|анімован\w* (пояснення|схем|діаграм)|动画讲解|动画解释|动画演示|"
                  r"アニメーションで説明|アニメーション解説|図解アニメ|애니메이션 설명|애니메이션으로 설명"),
    ("react", r"\breact\b|\bjsx\b|\btsx\b|componente|\bcomponent\b|composant|komponente|компонент|组件|コンポーネント|"
              r"\bapp\b|gioco interattiv|mini ?gioco|interactive game|jeu interactif|juego interactivo|jogo interativo|"
              r"interaktives spiel|интерактивн\w* игр|互动游戏|インタラクティブなゲーム"),
    # the four kinds of 2026-12-14: only their own names ("mappa" alone stays a map, "modulo python" code, "in the
    # form of" nothing, "board game" and "white board" not a board, "tablero de control" a dashboard)
    ("conceptmap", r"mapp[ae] (concettual|mental)|schem[ai] concettual|concept ?maps?|mind ?maps?|"
                   r"carte (conceptuelle|mentale)|mapa (conceptual|conceitual|mental|myśli|pojęć|koncepcyjn)|"
                   r"begriffslandkarte|gedankenkarte|mindmap|conceptkaart|begrippenkaart|hart[aă] (conceptual|mental)|"
                   r"myšlenkov\w* map|pojmov\w* map|fogalomtérkép|gondolattérkép|elmetérkép|begreppskarta|"
                   r"tankekarta|εννοιολογικ\w* χάρτ|νοητικ\w* χάρτ|(ментальн|концептуальн)\w* (карт|мап)|"
                   r"интеллект-карт|інтелект-карт|思维导图|概念图|マインドマップ|コンセプトマップ|마인드 ?맵|개념도"),
    ("timeline", r"linea del tempo|linea temporale|cronologi[ae]\b|cronolog[ií]a\b|cronistori|time ?lines?|"
                 r"chronolog(y|ies|ie)\b|frise chronologique|ligne (du|de) temps|l[ií]nea (de|del) tiempo|"
                 r"linha do tempo|zeitleiste|zeitstrahl|zeittafel|tijdlijn|oś czasu|axa timpului|časov\w* os[ay]\b|"
                 r"idővonal|tidslinje|kronologi\b|χρονολόγιο|χρονογραμμ|хронологи[яюие]\b|хронологі[яюї]|"
                 r"(временн|часов)\w* шкал|лент\w* времени|стрічк\w* часу|时间线|时间轴|年表|タイムライン|타임라인|연표"),
    ("form", r"calcolatric|calcolatore|\bmodul[oi]\b(?! (di |del )?(python|npm|node|js|javascript|java|kernel|rust|"
             r"go|perl|ruby|php)\b)|calculator|(?<!in the )(?<!the )\bforms?\b(?! of\b)|calculatrice|calculateur|"
             r"formulaire|calculadora|formulario|formulário|\w+rechner\b|\bformular\b|rekenmachine|formulier|kalkulator|"
             r"formularz|kalkulačk|formulář|számológép|kalkulátor|űrlap|kalkylator|\w*räknare\b|formulär|"
             r"αριθμομηχαν|калькулятор|计算器|表单|計算機|電卓|計算ツール|フォーム|계산기"),
    ("board", r"kanban|канбан|bachec[ae]|task ?board|(?<!white )(?<!black )(?<!on )(?<!key )\bboards?\b"
              r"(?! game| of )|tableau des tâches|tablero de (tareas|proyecto)|quadro de tarefas|aufgabenboard|"
              r"takenbord|tablic\w* zadań|(tablă|panou) de sarcini|nástěnk|tabule úkolů|feladattábla|uppgiftstavla|"
              r"πίνακα\w* εργασιών|доск\w* задач|дошк\w* завдань|看板|任务板|かんばん|タスクボード|작업 보드"),
    ("mermaid", r"mermaid|diagramm[ai] di flusso|flowchart|flow chart|diagramm[ai]\b|\bdiagrams?\b|diagramme de flux|"
                r"organigramme|diagrama|fluxograma|flussdiagramm|ablaufdiagramm|блок-схем|диаграмм|流程图|フローチャート"),
    ("svg", r"\bsvg\b|illustrazion|illustration|ilustraci|ilustraç|\blogo\b|\bicona\b|\bicon\b|логотип|иллюстрац|"
            r"插图|标志|ロゴ|イラスト"),
    ("slides", r"presentazion|\bslides?\b|diapositiv|presentation|présentation|presentaci|apresentaç|präsentation|"
               r"\bfolien\b|презентац|слайд|演示|幻灯片|スライド|プレゼン"),
    ("quiz", r"\bquiz|flash ?cards?|\bflashkarten|cartes? m[ée]moire|tarjetas de estudio|schede di studio|"
             r"questionari[oe]? a risposta|domande a risposta multipla|multiple.choice|викторин|тест с вариант|"
             r"测验|闪卡|クイズ|単語カード"),
    ("whiteboard", r"lavagna|whiteboard|tableau blanc|pizarra|quadro branco|lousa|\btafel\b|доск[аеуи]|白板|"
                   r"ホワイトボード"),
    ("dashboard", r"cruscott|dashboard|grafic[oi]|\bcharts?\b|tableau de bord|graphique|panel de control|gráfic|"
                  r"painel|diagramm\b|дашборд|график|仪表板|仪表盘|图表|ダッシュボード|グラフ"),
    ("spreadsheet", r"foglio di calcolo|\bfoglio\b|spreadsheet|\bsheet\b|tabell|tableur|feuille de calcul|\btableau\b|"
                    r"hoja de c[aá]lculo|\btabla\b|planilha|\btabela\b|kalkulation|таблиц|电子表格|表格|"
                    r"スプレッドシート|表計算|\bbudget\b"),
    ("document", r"documento|\bdocuments?\b|\bguida\b|\bguide\b|relazione|\breport\b|letter[ae]\b|\bletter\b|lettre|"
                 r"\bcarta\b|\bbrief\b|dokument|bericht|anleitung|\bgu[ií]a\b|informe|relatório|документ|"
                 r"руководств|письм|отч[её]т|文档|指南|信件|报告|ドキュメント|文書|ガイド|手紙|レポート|\bsaggio\b|"
                 r"\bessay\b|articolo|\barticle\b"),
    ("code", r"codice|snippet|\bcode\b|código|programmcode|\bкод\b|代码|コード|\bscript\b"),
    ("page", r"pagin[ae]|\bpages?\b|\bhtml\b|página|\bseite\b|страниц|网页|页面|ページ|sito|website|site web|sitio"),
))
WEAK_DASHBOARD = re.compile(r"\bdati\b|\bdata\b|données|\bdatos\b|\bdados\b|\bdaten\b|данны|数据|データ")
# A list (the tracker kind): only when nothing above matched, and only with interface.artifact_list_guess on (a turn
# with no kind before; "una pagina con una checklist" stays a page)
LIST_WORDS = re.compile(r"\btracker\b|check-?list|lista di controllo|cose da fare|\bto-?do\b|\blist[ae]\b|"
                        r"\belenc[oh]i?\b|\blists?\b|\bliste\b|\bbacklog\b|choses à faire|cosas por hacer|"
                        r"aufgabenliste|checkliste|списк|чек-лист|待办|清单|列表|リスト")

# A request that computes on given data keeps the code tools (it still ends with artifact_publish)
COMPUTE = re.compile(r"analizz|analy[sz]|analys|an[aá]lis|auswert|анализ|分析|\bfile\b|fichier|archivo|arquivo|"
                     r"\bdatei\b|файл|文件|ファイル|\.(csv|xlsx?|json|tsv|txt|ods)\b|allegat|attached|attachment|"
                     r"pièce jointe|adjunt|anexad|anhang|вложени|附件|添付")
# The tools that, offered in such a turn, the 9B model used instead of publishing (live 2026-11-15)
CODE_RIVALS = frozenset({"run_python", "python_session", "run_shell", "shell_session", "edit_file", "multi_edit",
                         "apply_patch", "list_directory", "read_file", "show_to_user", "write_file", "find_files"})
FILE_RIVALS = ARTIFACT_RIVALS | {"edit_document"}         # the selector already leaves ARTIFACT_RIVALS out
# live: "un artefatto SVG: un logo" -> generate_image; "un artefatto presentazione di 4 slide sul riciclo" ->
# generate_image (2026-11-16, 314 s and no artifact): left out while the request asks for no picture
KIND_RIVALS = {kind: frozenset({"generate_image"}) for kind in ("svg", "slides", "document", "whiteboard")}
# A deck / document asked "con immagini" (the owner, 2026-11-16, a slide deck: generate_image refused 4 times):
# the picture tools offered, their files copied into the artifact by artifact_publish (tools/artifacts/chat_pictures)
PICTURE_KINDS = frozenset({"slides", "document"})
PICTURE_TOOLS = ("generate_image", "download_file")
PICTURES = re.compile(r"immagin|\bfoto|fotograf|illustrazion|\bfigur[ae]\b|disegn|\bimages?\b|\bpictures?\b|"
                      r"\bphotos?\b|illustration|\bdrawings?\b|imagen|ilustraci|\bdibujos?\b|imagem|imagens|"
                      r"ilustraç|\bbild(?:er|ern)?\b|abbildung|изображ|картин|фото|иллюстрац|图片|图像|照片|插图|画像|写真|"
                      r"イラスト")
SVG_STRONG = re.compile(r"\bsvg\b|\blogo\b|\bicona\b|\bicon\b|логотип|标志|ロゴ")
PUBLISH = "artifact_publish"

# The simple source of each kind: what `content` is (two short lines at most)
FORMATS = {
    "spreadsheet": "content = CSV: a header row, then one row per line; a cell starting with = is a formula "
                   "(=B2*C2, =SUM(D2:D6)).",
    "document": "content = Markdown: '# Title', '## Section', lists, tables. Colour, alignment: only <span style="
                "\"color: #rrggbb; background-color: #rrggbb\">text</span> (either part), <div align=\"center|right|"
                "justify\">paragraphs, headings</div>.",
    "slides": ("content = Markdown: each slide starts with '# Title', then its '- point' lines; between slides a line "
               "'---' alone; colours and background only as '<!-- theme: warm|dark|minimal|bold|academic; accent: #hex -->' "
               "on the first slide, never written as slide text."),
    "dashboard": "content = a first line 'chart: line x=<column> y=<column>' (bar, line, pie), then CSV with a header "
                 "row.",
    "whiteboard": "content = one item per line: 'title: ...', 'note: ...', 'box: ...', 'arrow: <text> -> <text>'.",
    "mermaid": "content = Mermaid source: 'flowchart LR', then lines like 'A[Start] --> B[End]'.",
    # every name costs: the longest react note (proactive, compute) stays under MAX_NOTE_CHARS, not cut
    "react": "content = App.jsx: export default a component; imports: react, lucide-react, recharts, three, chart.js, "
             "framer-motion, @/components/ui/<name> (shadcn names, also calendar, sonner toast, carousel, command, "
             "chart, form, drawer, input-otp, resizable); Tailwind ok; colours var(--bg), var(--surface), var(--ink), "
             "var(--muted), var(--border), var(--accent) fit light/dark.",
    "svg": "content = one <svg viewBox=...> element, inline styles, no script.",
    "code": "content = the code only (or files=[{\"path\": \"snippet.py\", \"content\": ...}] to name the language).",
    "voice": "content = the text to read aloud; an optional first line 'voice: <name>'.",
    "tracker": "content = Markdown: '## Group' headings, then one item per line: '1. text', '- [ ] text', '- [x] text' "
               "(done); marks ⬜ to do, ⚠️ to verify, ❓ waiting, 🚫 on hold; 'ID — text' gives an item an id.",
    "page": "content = one HTML page with inline CSS and JS, nothing external.",
    "quiz": "content = Markdown: '# Title', then per question '## <question>' and its choices '- [ ] <wrong>' / "
            "'- [x] <right>', '> <why>'; a flashcard: '## <front>' with the back as text under it.",
    "infographic": "content = '# Title', a subtitle line, then lines 'stat: <value> | <label>', 'bar: <label> | "
                   "<number>', 'share: <label> | <number>', 'pie: <label> | <number>' (or donut:), 'point: <x> | "
                   "<number>' (a line chart), 'icons: <n> | <of n> | <label>', 'step: <title> | <text>', 'fact: <text>', "
                   "'quote: <words> | <who>', '## <heading>', 'source: <where>'.",
    "conceptmap": "content = '# <topic>', then one '- <idea>' line per branch and its sub-ideas indented under it "
                  "('  - <sub-idea>'); a few words each.",
    "timeline": "content = '# Title', then one event per line: '<date> | <title> | <short text>' (1969-07-20, 1914-1918, "
                "44 BC); optional '## <category>' headings and '#tag' words.",
    "form": "content = '# Title', lines 'field: <name> | <label> | number|text|select(a, b)|slider(min, max, step)|date|"
            "check | <default>', then 'out: <label> | <formula> | number|euro|percent|date'; a formula uses the names, "
            "+ - * / ^, min max round pow sqrt abs, if(test, a, b); a result is named by its label (Total cost: "
            "total_cost). No 'out:' line = a form that collects answers: also long|email|radio(a, b)|multi(a, b)|"
            "rating|file(pdf, 5); a * after the type = required; 'message: <thanks>'.",
    "board": "content = '# Title', then '## <column>' headings (To do, In progress, Done) and one "
             "'- <card> #tag @YYYY-MM-DD' line per card.",
    "projectmap": "content = '# <project>', then 'folder: <the project's folder>' (~/code/app); optional 'exclude: "
                  "tests, docs'. CarlEgid reads the files itself: never write the map.",
    "audiosummary": "content = '# Title', 'source: <what it sums up>' lines, then '## <chapter>' headings and short "
                    "paragraphs, from the sources only, for ONE narrator (no hosts, no dialogue); CarlEgid speaks it.",
    "explainer": "content = '# Title', a subtitle, 'box: <name>' lines (or circle:, diamond:, store:), then one step "
                 "per line: '<A> -> <B> [label] | <caption>' or '<A> | <caption>'. Shapes and words only.",
}


# One line, placeholders only (the 9B model copies examples literally)
PICTURE_NOTE = ("Pictures: generate_image (download_file for an image URL), then each on its slide as "
                "![<alt>](<the path it returned>) (image-text layout).")


# A dashboard on live data of a connector: the note then names the "source:" line (kinds/dashboard_hints.py)
LIVE = re.compile(r"connettor|connector|connecteur|conector|konnektor|коннектор|连接器|コネクタ|todoist|github|gitlab|"
                  r"calendar|calendario|jira|notion|linear|trello|in tempo reale|\blive\b|en direct|en vivo|"
                  r"ao vivo|в реальном времени|实时|リアルタイム")
LIVE_FORMAT = ("Live data of a connector: a line 'source: s connector=<name> operation=<a read operation>' and charts "
               "with source=s (agg=count to count rows).")


def guess_kind(text: str, lists: bool = False) -> str | None:
    """The artifact kind the words of the message name (KIND_WORDS order), "dashboard" for data words alone, then
    (lists: interface.artifact_list_guess, or a kind the model wrote) "tracker" for list words, else None."""
    lowered = str(text or "").lower()
    found = [kind for kind, words in KIND_WORDS if words.search(lowered)]
    if found and found[0] == "svg" and not SVG_STRONG.search(lowered):     # "slide con illustrazioni": a deck
        found = [kind for kind in found if kind in PICTURE_KINDS] or found
    if found:
        return found[0]
    if WEAK_DASHBOARD.search(lowered):
        return "dashboard"
    return "tracker" if lists and LIST_WORDS.search(lowered) else None


def asks_pictures(text: str) -> bool:
    """True when the message asks for pictures (images, photos, illustrations... in the interface languages)."""
    return bool(PICTURES.search(str(text or "").lower()))


def with_pictures(intent: dict[str, Any] | None) -> bool:
    """True for a deck / document whose request asks for pictures: generate_image and download_file offered."""
    return bool(intent) and bool(intent.get("pictures")) and intent.get("kind") in PICTURE_KINDS


def generates_pictures(intent: dict[str, Any] | None) -> bool:
    """True when generate_image may join the artifact turn: the user's own words asked for pictures and the request
    is not about news or real events (engine/assistant/factual_requests.py). Live 2026-12-14: "le notizie di oggi
    ... impagini dentro un'AppliCE" got four made-up photos of a brawl, an interview and a crash."""
    if not intent or intent.get("news"):
        return False
    if intent.get("kind") in KIND_RIVALS:       # svg / whiteboard never; slides / document only with pictures asked
        return with_pictures(intent)
    return bool(intent.get("pictures") or intent.get("asked_pictures"))


def rivals(intent: dict[str, Any]) -> frozenset[str]:
    """The tools left out of the artifact turn (the code tools apart): the file-making rivals, and generate_image
    unless the user asked for pictures (generates_pictures): an AppliCE never gets pictures nobody asked for."""
    kind_rivals = frozenset() if generates_pictures(intent) else frozenset({"generate_image"})
    return FILE_RIVALS | kind_rivals


def picture_tools(services: ToolCatalogue, tools: list, intent: dict[str, Any] | None) -> list:
    """The picture tools joined when the request asks for pictures (with_pictures), else nothing."""
    if not with_pictures(intent):
        return []
    present = {tool.name for tool in tools}
    names = PICTURE_TOOLS if generates_pictures(intent) else ("download_file",)   # news: only the source's photos
    return [found for name in names if name not in present for found in [services.tools.get(name)]
            if found is not None]


# The kinds the composer's "Artifact" choice may name (interface/js/components/composer_artifact_kind.js)
HINT_KINDS = frozenset({"document", "spreadsheet", "slides", "dashboard", "whiteboard", "page", "react", "mermaid",
                        "voice", "svg", "code"})


def chosen_kind(kind_hint: Any) -> str | None:
    """The kind picked in the composer, when it is one of HINT_KINDS."""
    kind = str(kind_hint or "").strip().lower()
    return kind if kind in HINT_KINDS else None


def for_turn(user_text: str, coding: bool, attachments: int = 0, kind_hint: Any = None,
             plan: bool = False, lists: bool = False) -> dict[str, Any] | None:
    """{kind, compute} when the message names an artifact and the turn is not a coding turn, or when the composer
    picked a kind (kind_hint, never in a plan turn), else None. lists: list words make a tracker (guess_kind)."""
    lowered = str(user_text or "").lower()
    compute = bool(attachments) or bool(COMPUTE.search(lowered))
    chosen = chosen_kind(kind_hint)
    live = {"live": True} if LIVE.search(lowered) else {}
    pictures = {"pictures": True} if asks_pictures(lowered) else {}
    # every kind: whether the user's words asked pictures at all, and whether the request is about real events
    facts = {**({"asked_pictures": True} if pictures else {}), **({"news": True} if about_news(lowered) else {})}
    if chosen and not plan:
        return {"kind": chosen, "compute": compute, "chosen": True, **(live if chosen == "dashboard" else {}),
                **(pictures if chosen in PICTURE_KINDS else {}), **facts}
    if coding or not ARTIFACT_INTENT.search(lowered):
        return None
    kind = guess_kind(lowered, lists)
    return {"kind": kind, "compute": compute, **(live if kind == "dashboard" else {}),
            **(pictures if kind in PICTURE_KINDS else {}), **facts}


# A change asked of the artifact open beside the chat (the reminder then names its id; nothing new is created)
CHANGE = re.compile(r"\b(cambi|modific|aggiung|togli|rimuov|sostitu|aggiorn|metti|rinomin|correggi|sposta|rendi|"
                    r"trasform|riscriv|accorci|allung|crea|inserisc|elimin|color|formatt|ordin|unisci|dividi|"
                    r"make\b|turn\b|rewrite|shorten|lengthen|create|insert|delete|put\b|colou?r|sort\b|format|"
                    r"change|add\b|remove|replace|update|rename|fix|move|modifie|ajout|supprim|remplac|añad|elimin|"
                    r"reemplaz|actualiz|mud[ae]|alter|adicion|remov|substitu|änder|füg|entfern|ersetz|aktualisier|"
                    r"измени|добав|удали|замени|обнови)|修改|添加|删除|替换|更新|変更|追加|削除|置き換")


def for_open(user_text: str, context: dict[str, Any] | None) -> dict[str, Any] | None:
    """{kind, compute, artifact_id, version} when the message asks to change the open artifact (or picked the quick
    action improve / shorten of a selection), else None."""
    asked = CHANGE.search(str(user_text or "").lower()) or (context or {}).get("action") in ("improve", "shorten")
    if not context or not asked or context.get("plan_complete"):     # all of it made by the plan: nothing to remind
        return None
    return {"kind": context.get("kind"), "compute": False, "artifact_id": context["id"],
            "version": context.get("version")}


def with_tools(services: ToolCatalogue, tools: list, intent: dict[str, Any] | None) -> list:
    """artifact_publish joined (no keyword needed), the code / file tools left out unless the request computes on
    given data; no intent: the same list."""
    if not intent:
        return tools
    left_out = rivals(intent)
    kept = [tool for tool in tools if tool.name not in left_out and (intent["compute"] or tool.name not in CODE_RIVALS)]
    if not any(tool.name == PUBLISH for tool in kept):
        found = services.tools.get(PUBLISH)
        kept += [found] if found is not None else []
    return kept + picture_tools(services, kept, intent)


def withheld(intent: dict[str, Any] | None, tools: list) -> frozenset[str]:
    """The tools the loop may not bring back in this turn (by name, find_tools, the lean hidden ones: the live run of
    2026-11-15 called create_spreadsheet and create_document by name): the file-making rivals always, the code tools
    unless the request computes on given data; a tool the turn offers anyway (a custom assistant's) is never one."""
    if not intent:
        return frozenset()
    offered = {tool.name for tool in tools}
    names = rivals(intent) | (frozenset() if intent.get("compute") else CODE_RIVALS)
    return frozenset(name for name in names if name not in offered)


def turn_note(intent: dict[str, Any] | None) -> str:
    """The model-facing note (plain English, at most MAX_NOTE_CHARS); "" without an intent."""
    if not intent:
        return ""
    kind = intent.get("kind")
    how = ("Use the tools you need on the given data, then make it with ONE artifact_publish call:"
           if intent.get("compute") else "Make the pictures first, then ONE artifact_publish call:"
           if with_pictures(intent) else "Make it with ONE artifact_publish call, no other tool first:")
    if kind:
        asked = ("The user chose the output: an ARTIFACT" if intent.get("chosen") else "This is long, self-contained "
                 "content: write it as an ARTIFACT" if intent.get("proactive") else "The user asks for an ARTIFACT")
        lines = [f"{asked} (kind {kind}). {how}",
                 f'artifact_publish(kind="{kind}", title="<short name>", content="<all of it>")', FORMATS.get(kind, ""),
                 LIVE_FORMAT if intent.get("live") else "", PICTURE_NOTE if with_pictures(intent) else ""]
    else:
        lines = [f"The user asks for an ARTIFACT. {how}",
                 'artifact_publish(kind="<document|spreadsheet|slides|dashboard|page|...>", title=..., content=...)']
    lines.append("Missing details: write a full draft with [placeholders]; do not ask first.")
    lines.append("Then answer in one short sentence; never write the content in the chat.")
    return "\n".join(line for line in lines if line)[:MAX_NOTE_CHARS]
