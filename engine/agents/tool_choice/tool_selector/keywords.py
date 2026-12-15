"""The keyword table of the tools (every language) and the match of a request against it."""

from __future__ import annotations

import re
from collections import OrderedDict


from engine.agents.intent.detectors import LINK_OBJECT, VERIFY_DEMAND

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


# Keywords -> tools: they cover the cases where the embedding alone can get it wrong.
# Multilingual user-input data (words that users type, in Italian and English): keep every word and add the
# equivalents of other languages to the same pattern. The text is lower-cased before matching.
KEYWORD_TOOLS: list[tuple[str, tuple[str, ...]]] = [
    (r"e-?mail|\bposta\b|\bmail\b|inbox", ("send_email", "read_email", "contacts_find", "contacts_save")),
    (r"calendario|appuntament|agenda|riunion|evento|meeting|\bsegna\b|prenot|fissa (un|una)|dentista|medico|visita|"
     r"(luned|marted|mercoled|gioved|venerd)[iì]|sabato|domenica|domani|dopodomani|alle \d|"
     r"calendar|appointment|\bevents?\b|\bbook (a|an|the)\b|booking|schedule (a|an)\b|dentist|doctor|"
     r"(mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|\bat \d", (
        "calendar_add_event", "calendar_list_events", "calendar_delete_event", "calendar_export")),
    (r"contatt|rubrica|numero di telefono|contact|address book|phone number", ("contacts_find", "contacts_save")),
    (r"\bgit\b|commit|repository|repo\b|branch|ramo|clona|\bclone",
     ("git_status", "git_diff", "git_log", "git_commit", "git_branch", "git_clone")),
    # Issue -> branch -> commits -> PR -> CI -> review (engine/integrations/forge)
    (r"\bissues? ?#?\d+|(^|\s)#\d+\b|(github|gitlab) issues?|issues? (on|in|from) (github|gitlab)|segnalazion",
     ("forge_issue", "git_start_branch")),
    (r"pull request|\bprs?\b|merge request|\bmrs?\b|\bpush\b|commit plan|conventional commit|"
     r"apri (una |la )?(pr|mr)|(pubblica|carica) (il )?(branch|ramo)|\b(branch|ramo)\b.{0,40}\bremot|\bpush\w*|"
     r"publish (the |this )?branch", ("git_commit_plan", "git_commit_changes", "git_push", "forge_pr")),
    (r"\bthe ci\b|\bci ?/ ?cd\b|\bci (is|run|job|jobs|check|checks|fail\w*|pipeline|log)\b|pipeline|github actions|gitlab ci|check runs?|\bchecks?\b.{0,30}(fail|red|pass|green)|"
     r"workflow run|build (is )?(red|failing|broken)", ("forge_ci", "git_push")),
    (r"review comments?|reviewer|revisor|commenti (della |di )?review|review threads?|\bpr (comments?|feedback)",
     ("forge_review", "forge_pr")),
    # Review / security review of the changes or the project (engine/tools/code/review_changes.py, keyword-only)
    (r"\breview|revisión|revisão|revisiona|rivedi (il|i|le|questo|queste|questi) |\baudit|vulnerab|securit|"
     r"sicurezz|sécurité|revue de code|seguridad|segurança|sicherheit|ревью|безопасност|аудит|代码审查|安全审查|"
     r"审计|漏洞|レビュー|セキュリティ|監査", ("review_changes",)),
    (r"changelog", ("changelog_entry",)),
    (r"\bservers?\b|porta \d|port \d|localhost|127\.0\.0\.1|aspett|attendi|wait (for|until)|finché|until .{0,30}(ready|up|open)|"
     r"in background|background job|avvia .{0,20}(server|servizio)|start .{0,20}(server|service)", ("shell_session", "wait_for")),
    # Image creation: generate_image is in CORE_TOOLS but not in CODING_TOOLS (a chat with a project open)
    (r"immagin|\bfoto|fotograf|disegn|illustraz|ritratt|dipint|wallpaper|\blogo\b|"
     r"\bimages?\b|\bpictures?\b|\bphotos?\b|drawing|illustration|portrait|painting", ("generate_image",)),
    (r"music|canzon|\bbran[oi]\b|melodia|\bsongs?\b|melody", ("generate_music",)),
    (r"video|filmato|\banima(?!l)|movie|footage", ("generate_video", "show_to_user", "web_search")),
    (r"(estendi|prolung|allung|continua|extend|continue|lengthen).{0,40}(video|filmato|clip)|"
     r"(video|filmato|clip).{0,40}(estendi|prolung|allung|continua|extend|continue|lengthen)", ("extend_video",)),
    (r"colonna sonora|sottofondo|narrazion|voce fuori campo|audio (al|nel|sul) video|soundtrack|background music|"
     r"narrat|voice-?over|(add|with) (audio|music|sound)", ("add_audio_to_video",)),
    (r"(ridimension|risoluzion|resiz|resolution|rescal|riscal|downscal|upscal)\w*.{0,40}(video|filmato|clip|\.mp4|\.mov|"
     r"\.mkv|\.webm)|(video|filmato|clip|\.mp4|\.mov|\.mkv|\.webm).{0,40}(ridimension|risoluzion|resiz|resolution|"
     r"rescal|riscal|downscal|upscal|\b(480|720|1080|1440|2160)p\b|\b4k\b)", ("resize_video",)),
    (r"voce|vocale|parla|leggi ad alta|audio|mp3|podcast|voice|\bspeak|read (it |this |that )?(aloud|out loud)",
     ("text_to_audio", "speak_with_voice", "list_voices", "save_voice", "transcribe_audio")),
    (r"trascri|registrazione|\bwav\b|\.wav|\bm4a\b|transcri|recording", ("transcribe_audio",)),
    (r"\bzip\b|\.zip|\brar\b|\.rar|\b7z\b|\.7z|\btar\b|\.tar|\barchivi|\.gz|compress|archive|unpack|"
     r"\.(zst|lz4|xz|bz2|iso|cab|cpio|deb|rpm|xar|lzh|lha|arj|jar|whl|apk|tgz|txz)\b", ("extract_archive", "inspect_file")),
    (r"\.mat\b|\.rds|h5ad|hdf5|fastq|fasta|\bbam\b|\bvcf\b|parquet|dataset|matlab", ("inspect_file", "extract_archive", "python_session")),
    # Statistical data files (SPSS, Stata, SAS, R workspaces). Not the bare words "stata" (Italian "been") or "sas"
    (r"\.(sav|zsav|por|dta|sas7bdat|xpt|rdata|rda)\b|\bspss\b|\bpspp\b|sas7bdat|\bstata ?(file|dataset|data|\.dta)|"
     r"\bfile (di |in )?stata\b", ("inspect_file", "python_session")),
    (r"scansion|ocr|scontrin|fattur|foto di un document|testo dall'immagine|"
     r"\bscan|receipt|invoice|photo of a document|text (from|in) (the|an|this) image", ("ocr_document",)),
    (r"modific\w* (l'|la |questa )?immagine|scontorn|sfondo|ingrandi|upscale|ritocc|variant|"
     r"(edit|modif|chang)\w* (the |this |that |my )?(image|picture|photo)|cut ?out|transparent background|"
     r"(remov|chang|replac|blur)\w* (the |its )?background|background (of|from|in) (the|this|that|my) (image|picture|photo)|"
     r"enlarge|retouch|variation", ("edit_image", "upscale_image", "analyze_image")),
    (r"schermo|desktop|screenshot|clicca|finestra|tastiera|mouse|screen|\bclick|window|keyboard",
     ("take_screenshot", "mouse_click", "keyboard_type", "keyboard_key", "open_path")),
    # Computer audio output (tools/system_volume_tools.py): with no player open, "alza il volume" is the system volume
    (r"\bvolume\b|\baudio del (pc|computer|portatile)\b|\b(alza|abbassa|aumenta|diminuisci)\b.{0,20}\b(audio|suono)\b|"
     r"\b(muto|silenzia|mute|unmute)\b|louder|quieter|lautst|\bvolumen\b|громкост|音量",
     ("system_volume", "media_control")),
    # Hardware temperatures (tools/hardware_sensor_tools.py). Not the weather: a component or "overheating" is needed
    (r"temperatur\w*.{0,30}\b(cpu|gpu|processor\w*|scheda (video|grafica)|pc|computer|portatile|laptop|sistema|"
     r"disco|ssd|nvme|hardware|core)\b|\b(cpu|gpu|processor\w*|scheda video|ssd|nvme)\b.{0,20}\btemp|"
     r"surriscald|overheat|lm.?sensors|nvidia-smi|thermal|termic|ventol|\bfan speed\b|"
     r"(température|temperatur der|температур\w*) (du |des |de la )?(cpu|gpu|processeur|prozessor|процессор|видеокарт)|"
     r"(cpu|gpu)\s*温度", ("hardware_sensors",)),
    # Weather of a place (tools/weather_tools.py). "tempo" alone is "time" ("che tempo ci vuole"), "venti" is also
    # "twenty", "pioggia di meteore" is astronomy, "previsioni di vendita" business: only weather phrases match
    (r"\bmeteo\b|che tempo (fa|far[aà]|ha fatto|faceva|c'[eè])|previsioni (del tempo|meteo)|\bpiov(e|er[aà]|uto|ere)\b|"
     r"\bpiogg\w*\b(?! di (meteor|stelle))|\bnevic\w*|\bgrandin\w*|\btemporal[ei]\b|\bvento\b|\bventos[oa]\b|"
     r"\braffich\w*|\bumidit[aà]\b|temperatur[ae] estern[ae]|"
     r"\bweather\b|\b(weather|rain|snow|wind|temperature)\b.{0,40}\bforecast|\bforecast\b.{0,40}\b(weather|rain|"
     r"snow|wind|temperature|today|tomorrow|tonight|weekend)\b|\b(will it|going to) (rain|snow)\b|\brain(fall|y|ing)?\b|"
     r"\bsnow(fall|ing|y)?\b|\bwindy?\b(?!\s+(down|up)\b)|\bhumidity\b|(outside|outdoor) temperature|"
     r"how (hot|cold|warm) is it|m[ée]t[ée]o\b|\bwetter\b|qu[ée] tiempo hace|previs[aã]o do tempo|погод\w*|天气|天気|"
     # "il tempo" of a place or a moment ("com'è il tempo fuori", "del tempo da queste parti oggi"), never a duration
     # ("non ho tempo oggi", "il tempo libero", "il tempo di risposta", "quanto tempo"): the owner's 2026-10-24
     r"\bcom'?[eè]\s+(?:\w+\s+)?il tempo\b(?!\s+(?:di|per|libero|che))|\bcome sar[aà] il tempo\b|"
     # (live 2026-11-08: a question on today's weather "here", with the city after it, got no weather tool: 30 chars)
     r"\b(?:del|il) tempo\b(?!\s+(?:di|per|libero|che|reale|da perdere))[^.?!]{0,40}?\b(?:da queste parti|qui fuori|"
     r"fuori|stamattina|questa mattina|stasera|stanotte|qui|oggi|domani|dopodomani|in giornata|nel weekend)\b",
     ("weather",)),
    # "temperatura" alone may be the computer's: with a place or a time word, and no component named in the request
    (r"(?s)^(?!.*\b(cpu|gpu|ssd|nvme|processor\w*|scheda (video|grafica)|hardware)\b).*?"
     r"(temperatur[ae] (c'[eè]|ci sono|fa\b|far[aà]|oggi|domani|stasera|stanotte|fuori|a |ad |in )|"
     r"temperature (outside|today|tomorrow|tonight|in [a-z]))", ("weather",)),
    # Browser agent: interactive web pages (forms, buttons, log-ins, bookings). Multilingual user-input data
    (r"compila\w* (il |un |questo )?(modulo|form)|fill (in |out )?(the |a |this |that )?(web )?form|submit (the |a |this )?form|"
     r"(clicca|premi) (sul|il) (bottone|pulsante)|click (on )?the (button|link)|on the (website|site|page),? (click|fill|log ?in)|"
     r"\bbrowser\b|naviga (sul|nel) sito|navigate (to|the) (site|website)|accedi al sito|log ?in (to|on) (the |my )?(site|website)|"
     r"remplir (le|un) formulaire|rellenar (el|un) formulario|formular ausfüllen|preencher (o|um) formulário|"
     r"заполни\w* форм|填写表单|フォームに入力", ("browser",)),
    (r"apri (il|la|lo)? ?(file|cartella|programma)|xdg|open (the |this |that |my )?(file|folder|program|app)", ("open_path",)),
    (r"comando|terminale|\bshell\b|\bbash\b|installa|\bpip3?\b|ffmpeg|\bcommand|terminal|\binstall", ("run_shell", "install_package")),
    (r"latex|\.tex\b|pdf|\bword\b|docx|pptx|\bslides?\b|presentazion|\bexcel\b|xlsx|\bfogli[oe]?\b|\blibr[oi]\b|\bfonts?\b|"
     r"presentation|spreadsheet|\bsheet|\bbook\b", ("create_document", "create_spreadsheet", "compile_latex", "list_fonts")),
    (r"ricerca approfondita|report|rapporto|analisi approfondita|stato dell'arte|confronto|"
     r"deep research|in-?depth (research|analysis)|state of the art|comparison|\bcompare", ("deep_research",)),
    # Answers read aloud by the interface: "rispondimi a voce", "parlami", "answer out loud"
    (r"a voce|ad alta voce|parlami|parla(mi)? con me|rispondi\w* .{0,30}vo(ce|calmente)|leggi\w* .{0,20}(risposte|ad alta)|"
     r"in diretta|\bparlato\b|sintesi vocale|voce sintetica|non sento (la |nessuna |alcuna )?voce|leggimel\w*|"
     r"out loud|aloud|by voice|speak to me|talk to me|answer .{0,20}voice|smetti di parlare|stop (talking|speaking)|"
     r"text to speech|read (it|this) (to me|aloud)",
     ("speak_replies",)),
    # The user's own camera (interface camera mode): "what do you see in the webcam", "look at me"
    (r"webcam|web cam|telecamera|fotocamera|\bcamera\b|cosa vedi|che vedi|guardami|guarda (qui|questo|questa|cosa)|"
     r"what do you see|look at (me|this)|can you see (me|this)", ("look_through_camera",)),
    (r"webcam|immagine (online|dal web)|foto (online|dal web)|(image|picture|photo) (online|from the web|on the web)",
     ("look_at_image_url", "fetch_webpage")),
    (r"annunc|prezz|negozi|prodott|compra|acquist|\bads?\b|classified|price|\bshop|product|\bbuy\b|purchas",
     ("view_webpage", "fetch_webpage", "show_to_user")),
    # Links / streams / downloads the user wants to WORK ("make sure", "che funzioni"): check_links opens them before
    # they are promised. The same phrases as the Intent Contract's link lines (intent/detectors.py
    # wants_verified_links), so the tool its note names is offered; anchored lookaheads: both parts anywhere
    (rf"^(?=[\s\S]*{LINK_OBJECT.pattern})(?=[\s\S]*{VERIFY_DEMAND.pattern})",
     ("check_links", "fetch_webpage", "view_webpage")),
    (r"dove (siamo|mi trovo)|\bposizione\b|vicino a me|\bmeteo\b|where (am i|are we)|my location|near me|nearby|weather", ("locate_me",)),
    (r"promemoria|ricordami|ogni (giorno|mattina|sera|lunedi|settimana)|programma|"
     r"reminder|remind me|every (day|morning|evening|monday|week)|schedule|"
     # a callback in this chat ("richiamami tra dieci minuti", "tra un'ora mi scrivi", "call me back")
     r"richiamami|chiamami|mi (ri)?chiami|scrivimi|mi (ri)?scrivi|fatti sentire|ricontattami|"
     r"call me back|get back to me|write to me (again |later|in )|ping me|check (in|back) with me",
     ("schedule_task", "list_scheduled_tasks", "cancel_scheduled_task")),
    (r"cartell\w* (da )?indicizz|aggiungi (la )?cartella|i miei documenti|"
     r"folders? to index|index (the |this |my |a )?folder|add (the |this |my |a )?folder|my documents",
     ("add_knowledge_source", "list_knowledge_sources", "search_documents")),
    # A lasting fact to keep (P2-9: remember is no longer sent with every request). Multilingual user-input data;
    # "ricordami" / "remind me" are reminders (schedule_task above), not facts
    (r"\bricorda(ti)? (che|di|questo|quest|il mio|la mia|i miei|le mie|sempre)|\btieni a mente|\bmemorizza|"
     r"\bnon dimenticar|\bsegnati (che|questo)|remember (that|this|my|me as)|keep in mind|don'?t forget (that|my)|"
     r"souviens-toi|rappelle-toi que|recuerda que|merk dir|lembra-te|запомни|记住|覚えて", ("remember",)),
    # The user's own to-do list ("To do for you", memory/user_actions.py): hand-offs, "remind me", "what's left?"
    (r"\bsudo\b|ricordamelo|segnamelo|cosa (devo|mi resta da|rimane da) fare|da fare per me|cose da fare|"
     r"remind me to (run|do|install)|add (it|this|that) to my (to-?do|list)|what'?s left|what do i (still )?(need|have) to do|"
     r"my to-?do|rappelle-moi|recuérdamelo|erinnere mich|lembre-me|напомни|提醒我|待办|やること",
     ("add_user_action", "list_user_actions")),
    (r"abilit|come si fa|ricorda come|\bskill|how (do you|do i|to) do|how is it done|remember how",
     ("save_skill", "search_skills")),
    (r"parallel|contemporane|in parallelo|simultaneous|at the same time|concurrent", ("delegate_parallel",)),
    (r"modello|chiedi a|altro llm|\bmodel|\bask another|(another|other) llm", ("ask_model",)),
    (r"progetto|cartella del codice|repository|apri .*cartella|project|code folder|codebase|open .*folder",
     ("open_project", "close_project")),
    (r"annulla|ripristina|torna (come|a) prima|undo|revert|restore|roll ?back|go back to (how|the way)", ("undo_changes",)),
    (r"\barena\b|più tentativi|prova (più|diverse) soluzioni|diversi (tentativi|approcci)|più approcci|"
     r"try (several|multiple|different) (approaches|solutions|attempts)|(several|multiple) (attempts|approaches)|best of \d",
     ("arena",)),
    (r"\bcontainers?\b|contenitor[ei]|conteneurs?|contenedor(es)?|контейнер|コンテナ|容器|environment\.ya?ml|"
     r"parallel (copies|attempts)|tentativi in parallelo|copie (isolate )?in parallelo", ("container_task", "arena")),
    (r"worktree|copia isolata|in isolamento|isolated cop|in isolation", ("arena", "delegate_task", "delegate_parallel", "enter_worktree", "exit_worktree")),
    (r"team (mode|task)|\bteam of agents|modalità team|squadra di agenti|in team\b|mode équipe|equipo de agentes|"
     r"team-?modus|modo equipe|командн\w+ режим|チームモード|团队模式", ("team_task",)),
    # Scripted multi-agent workflows (engine/agents/workflows): run one, write one, resume one
    (r"\bworkflows?\b|(^|\s)/workflow:|flusso di lavoro|flussi di lavoro|flux de travail|flujo de trabajo|"
     r"fluxo de trabalho|arbeitsablauf|рабочий процесс|工作流|ワークフロー", ("run_workflow",)),
    (r"knowledge base|engineering knowledge|base di conoscenza|conoscenza del progetto|document the project|"
     r"documenta il progetto|\.carlegid/knowledge|conventions of the project|convenzioni del progetto",
     ("project_knowledge",)),
    # Structured debugging (agents/debug_mode.py): bug reports, failing tests, tracebacks, regressions
    (r"\bbug|debug|traceback|stack ?trace|crash|regression|regressione|bisect|failing test|test (fail|fallisc)|"
     r"non funziona|doesn'?t work|does not work|"
     r"\b(type|value|key|index|attribute|name|import|runtime|syntax|assertion|reference|zerodivision|recursion)error\b",
     ("start_debugging", "git_bisect", "trace_execution", "localize", "minimize_failure")),
    # Runtime probes: edge cases, performance / complexity (engine/coding/assist/probes)
    (r"edge ?cases?|casi limite|corner cases?|complessit|complexity|big[- ]?o\b|too slow|troppo lent|ottimizz|optimi[sz]|"
     r"performan|lent[oa] con|scal(a|ing|abil)|grenzfäll|cas limites?|casos l[ií]mite|граничн|边界情况|エッジケース",
     ("probe_function",)),
    # Real usage examples of an API (project code, doctests, the installed package)
    (r"how (do i|to) use|usage example|example of (using|use)|esempio d'?uso|esempi d'?uso|come si usa|come usare|"
     r"beispiel|exemple d'utilisation|ejemplo de uso|exemplo de uso|пример использования|用法示例|使用例",
     ("usage_examples",)),
    # Fault localization on demand: where is the bug / which code to change
    (r"locali[sz]|where (is|does) the (bug|error|problem)|which (file|function|code) .{0,30}(bug|wrong|change)|"
     r"dove (si trova|sta|è) (il|l') ?(bug|errore|problema)", ("localize",)),
    # Run-and-observe check of a web app (headless browser, no interaction)
    (r"console (error|log)|errori? (in|della|nella|di) console|blank page|white screen|pagina (bianca|vuota)|"
     r"schermata bianca|(check|test|open|verify|controlla|verifica|prova|apri) (the |my |la |il |l'|lo )?"
     r"(web ?app|app web|frontend|front-end|sito|website|pagina web|web page)", ("check_app",)),
    # Deterministic quality gate: mutation testing of the changed lines, SBOM of the dependencies
    (r"mutation|mutant|mutazion|mutanti|\bsbom\b|bill of materials|cyclonedx|distinta (dei|delle) (componenti|dipendenze)",
     ("mutation_test", "generate_sbom")),
    # Structured refactors (language server / jedi): rename a symbol, change a signature, move a module
    (r"\brenam|\brefactor|rinomin|cambia (il )?nome|change (the )?signature|firma della funzione|"
     r"(add|remove|aggiungi|rimuovi) (a |an |the |un |il )?(parameter|argument|parametro|argomento)|"
     r"(move|sposta) (the |il |la |lo )?(file|module|modulo)", ("refactor", "code_navigation")),
    # Multi-hop code graph (callers of callers, implementations, import chains): one code_graph call instead of one per hop
    (r"who (calls|uses|imports)|call (graph|chain|hierarchy|tree|path)|\bcallers? of\b|\bcallees\b|subclass|"
     r"implementations? of|(classes|types) (implementing|inheriting)|import (chain|graph)|(files|modules) importing|"
     r"chi (chiama|usa|importa)|chiamant[ie]|catena di chiamate|grafo delle chiamate|sottoclass|implementazion[ie] di|"
     r"qui appelle|quién llama|wer ruft|quem chama|кто вызывает|调用链|呼び出し元", ("code_graph",)),
    # Broad questions about a codebase: the context-isolated explorer
    (r"where is .{1,60} (handled|defined|used|implemented)|how does .{1,60} work|find all (the )?usages|"
     r"across the (code ?base|project|repo)|dove (viene|è) .{1,60} (gestit|definit|usat)|come funziona .{1,60} nel codice",
     ("explore",)),
    (r"dimentica|cancella (il )?ricordo|forget|(delete|erase|remove) (the |that |this )?memory", ("forget",)),
    (r"l'altra volta|altr[ae] chat|avevamo|abbiamo (gia'|già|parlato|fatto|visto)|ne abbiamo parlato|chat precedent|"
     r"conversazion\w+ (passat|precedent|scors)|l'altro giorno|settimana scorsa|come (avevo|avevamo)|"
     r"last time|(other|another|previous|earlier|past) (chat|conversation)|the other day|last week|as (i|we) (had|said|did)|"
     r"we (have |had |already |previously )*(talked|discussed|spoke|done|seen)", ("search_conversations",)),
    (r"scarica|download", ("download_file",)),
    (r"\brss\b|\batom\b|\bfeed|podcast", ("read_feed",)),
    # Media player panel (tools/media_player_tools.py): play, queue and control videos, music, podcasts, local files
    (r"podcast|riprodu|\bplay\b|\bmetti(mi)? (su |la |il |lo |un |una |dell[ae] |qualcosa)|ascolt|canzon|\bbran[oi]\b|"
     r"music|\bsongs?\b|playlist|\bcoda\b|\bqueue\b|\bpausa\b|\bpause\b|\bvolume\b|\briprendi\b|\bresume\b|"
     r"dall'inizio|from the (beginning|start)|youtube|soundcloud|internet archive|archive\.org|episodi|episodes?\b|"
     r"\.mp3|\.flac|\.m4a|\blisten|écoute|escucha|anhören|hören|ouvir|слушать|播放|再生",
     ("play_media", "media_control")),
    (r"\.csv|\.xlsx|\.tsv|dataset|tabella|grafic|\bchart|\bplot|istogramma|esplora\w* i dati|\bdati\b|"
     r"\btable|\bgraph|histogram|explor\w* the data|\bdata\b", ("show_data",)),
    # An artifact's runtime (engine/tools/artifacts): its shared database, its comments
    (r"(?:artefatt|\bapplic[ei]s?\b)\w*.{0,40}\b(dati|database|db|voti|righe|tabell\w*)\b|\b(dati|database|db)\b.{0,40}(?:artefatt|\bapplic[ei]s?\b)|"
     r"artifact\w*.{0,40}\b(data|database|db|votes|rows|records)\b|\b(data|database|db)\b.{0,40}artifact",
     ("artifact_data",)),
    (r"comment\w*.{0,40}(artefatt|artifact|\bapplic[ei]s?\b)|(artefatt|artifact|\bapplic[ei]s?\b)\w*.{0,40}comment", ("artifact_comments",)),
    (r"riassum|riassunt|sintesi|sintetizza|summar|di cosa parla|pdf lungo|\d+ pagine|"
     r"what is .{1,40} about|what's .{1,40} about|long pdf|\d+ pages", ("summarize_document",)),
    (r"video|filmato|\.mp4|\.mkv|\.mov|\.webm|movie|footage", ("analyze_video",)),
    # 3D models: printing (STL, 3MF, G-code) and Blender (OBJ, GLB, .blend). "stl" alone also names the C++ library
    (r"\.stl\b|\bstl\b(?! ?(container|vector|map|librar|algorithm|iterator|string))|\b3mf\b|\.obj\b|\bobj (file|model)|"
     r"wavefront|\bglb\b|\bgltf\b|blender|\.blend\b|\bg-?code\b|\bslicer\b|\.ply\b|\.fbx\b|\.step\b|\.stp\b|\.iges?\b|"
     r"stampa(nte|re|to|ta)? (in )?3d|3d[- ]?print|modell\w* 3d|3d[- ]?model|oggetto 3d|figur\w* 3d|mesh 3d|3d mesh|"
     r"3d (file|object|figure|shape|part)|file 3d|fichier 3d|archivo 3d|3d-datei|"
     r"imprimante 3d|impression 3d|imprimer en 3d|mod[eè]le 3d|3d-drucker|3d-druck|3d-modell|impresora 3d|impresi[oó]n 3d|"
     r"imprimir en 3d|modelo 3d|impressora 3d|impress[aã]o 3d|3d[- ]?принтер|3d[- ]?печат|3d[- ]?модел|3d打印|3d模型|"
     r"3dプリン|3dモデル", ("create_3d_model", "inspect_file")),
    # MIDI files: create (score -> .mid + piano roll + WAV) and read (.mid / .midi / .kar). French "midi" = noon
    # ("à midi", "ce midi") is left out
    (r"(?<!à )(?<!ce )(?<!le )(?<!vers )(?<!après )(?<!après-)\bmidi\b|\.midi?\b|\.kar\b|spartit|melodi|"
     r"giro di accordi|progressione (di )?accordi|\bmelod(y|ies)\b|chord progression|drum (groove|pattern|loop|beat)|"
     r"ritmo di batteria|pattern di batteria|partition (de musique|musicale)|mélodie|grille d'accords|partitura|"
     r"melod[ií]a|progresi[oó]n de acordes|\bnotenblatt|akkordfolge|schlagzeug-?(groove|pattern|rhythmus)|"
     r"progress[aã]o de acordes|мелоди|партитур|аккорд|旋律|乐谱|和弦|メロディ|楽譜|コード進行",
     ("create_midi", "inspect_file")),
    # Fritzing sketches, breadboards, circuits and wiring diagrams ("circuit breaker" and short circuits excluded)
    (r"fritzing|\.fzz\b|\.fzpz?\b|\.fz\b|breadboard|bread board|protoboard|basetta (sperimentale|millefori)|"
     r"steckplatine|steckbrett|plaque d'essai|placa de pruebas?|макетн\w* плат|面包板|ブレッドボード|"
     r"(?<!short-)(?<!short )\bcircuit(?!s? ?breaker)|\bcircuit[oi]\b|\bcircuitos\b|\bschaltung|schaltplan|"
     r"электрическ\w* схем|принципиальн\w* схем|电路|回路図|schem[ai] (elettric|elettronic)|\bschematic|"
     r"sch[ée]ma (électrique|électronique)|esquema (el[ée]ctrico|electr[óo]nico|eletr[ôo]nico)|netlist|\bpcb\b|"
     r"circuito stampato|printed circuit", ("create_fritzing", "edit_fritzing", "inspect_file")),
    # Geographic / GPS / sport files: GPX, GeoJSON, KML/KMZ, shapefiles, GPS tracks, Garmin FIT, TCX ("km", "km/h"
    # and "fit" as an English word do not match)
    (r"\.fit\b|\bfit[- ]?(file|datei|fichier)|\b(file|fichier|archivo|datei|arquivo) \.?fit\b|garmin|\.tcx\b|\btcx\b|"
     r"\bgpx\b|geojson|\bkml\b|\bkmz\b|shapefile|\.shp\b|\bshp\b|waypoint|google earth|"
     r"\bgps\b ?(track|trace|route|file|log|data)|(track|trace|traccia|tracciato|percorso|file|registrazione|log|"
     r"fichier|archivo|ruta|datei) (del |di |de )?gps\b|gps-?(track|datei|strecke|spur)|gps[- ]?трек|трек gps|"
     r"gps ?轨迹|gps ?ログ|gps ?トラック", ("create_geo_file", "convert_geo_file", "inspect_file")),
    # Sheet music: MusicXML, ABC notation, MuseScore, LilyPond, scores (the bare words "score" and "abc" are too common)
    (r"musicxml|\.mxl\b|\.abc\b|\babc[- ]?(notation|tune|file)|notazione (abc|musicale)|musescore|\.mscz\b|\.mscx\b|"
     r"lilypond|sheet music|music(al)? (score|notation)|spartit|partitura|partition (de musique|musicale)|"
     r"notation musicale|notaci[oó]n musical|nota[cç][aã]o musical|notenblatt|notenschrift|\bnoten (schreiben|setzen)|"
     r"нотн\w* (запис|текст)|\bноты\b|партитур|乐谱|五线谱|楽譜|"
     # vocal / choral scores, the other score formats and sheet-music recognition (OMR)
     r"\.mei\b|music encoding initiative|\.krn\b|humdrum|\*\*kern|\.capx\b|\bcapella[- ](file|score|datei|xml)|"
     r"\.nwctxt\b|\.nwc\b|noteworthy composer|\bsatb\b|\bchoir (score|parts?|arrangement|layout)|choral score|"
     r"chorpartitur|vierstimmig|coro a (4|quattro) voci|partition chorale|optical music recognition|\bomr\b|"
     r"audiveris|lead sheet", ("create_score", "inspect_file")),
    # Columnar and scientific array files (Parquet / Feather / Arrow IPC, NetCDF 3 / 4, HDF5): carlegid_data
    (r"\.(parquet|pq|feather|arrows?|nc[34]?|netcdf|h5|he5|hdf5?)\b|netcdf|\bfeather (file|format)|"
     r"\barrow (ipc|file|format)\b|apache arrow", ("inspect_file", "python_session")),
    # SQLite databases: read-only queries and changes on a copy (the bare word "database" is too common)
    (r"sqlite|\.(db3?|s3db|sl3|gpkg)\b", ("query_sqlite", "edit_sqlite", "inspect_file")),
    # Photo formats the image tools cannot open: Photoshop, camera RAW, OpenEXR, HEIC / HEIF / AVIF ("raw" alone is
    # too common: only with photo / camera / file words, or the RAW extensions)
    (r"\.psd\b|\.psb\b|photoshop|\bpsd\b|\.cr2\b|\.cr3\b|\.nef\b|\.arw\b|\.dng\b|\.orf\b|\.raf\b|\.rw2\b|"
     r"\b(cr2|cr3|nef|dng|arw)\b|\.exr\b|openexr|\bexr\b|\.heic\b|\.heif\b|\bheic\b|\bheif\b|\.avif\b|\bavif\b|"
     r"camera raw|raw (photo|image|file)s?\b|(photo|foto|image|file|immagin\w|scatt\w)s? raw\b|"
     r"\bfoto raw|photo raw|fichier raw|archivo raw|raw-?(datei|foto|bild)|raw-?файл|raw照片|raw画像|"
     r"livell\w* (di |del |dello )?(photoshop|psd)|calques? (photoshop|psd)|ebenen (der |einer )?psd",
     ("convert_photo", "inspect_file", "analyze_image")),
    # KiCad files, Gerber and Excellon drill files (fabrication outputs of a PCB)
    (r"\bkicad\b|\.kicad_(sch|pcb|sym|mod|pro)\b|eeschema|pcbnew|\bgerber|\.gbr\b|\.gtl\b|\.gbl\b|\.gko\b|"
     r"\bexcellon\b|\.drl\b|drill file|file di foratura|fichier de per[çc]age|archivo de taladr|bohrdatei|"
     r"файл сверлени|钻孔文件|ドリルファイル", ("create_kicad_schematic", "edit_kicad", "inspect_file")),
    # DXF / DWG drawings, laser cutting and CNC outlines
    (r"\bdxf\b|\.dxf\b|\bdwg\b|\.dwg\b|autocad|librecad|\bqcad\b|laser ?cut|laser-cut|taglio laser|"
     r"tagliare al laser|incisione laser|d[ée]coupe laser|corte (por |a |con )?l[áa]ser|laserschneid|lasergravur|"
     r"\bcnc\b|fresatrice|fraiseuse|fresadora|cnc-fräs|лазерн\w* резк|激光切割|レーザーカット",
     ("create_dxf", "inspect_file")),
    # Sweet Home 3D homes (.sh3d): the measured summary and the floor plan; edits into a new copy (sh3d_edit)
    (r"\.sh3d\b|\bsh3d\b|sweet ?home ?3d", ("inspect_file", "sh3d_edit")),
    # Subtitles: written from a transcription or edited (shift, retime, split, merge, renumber, convert, validate).
    # ".ssa" never after the Italian titles dott. / prof. / avv. ("la dott.ssa" is a person, not a file)
    (r"\.srt\b|\.vtt\b|\w\.ass\b|\w(?<!dott)(?<!prof)(?<!avv)\.ssa\b|substation alpha|webvtt|\bsubtit|sottotitol|\bcaptions?\b(?! (of|for) (the |a )?(image|photo|picture|figure))|"
     r"sous-titr|subt[ií]tul|untertitel|\blegendas\b|субтитр|字幕", ("subtitles",)),
    # Transcripts with speakers (who speaks when), voice enrollment, and the formats of that work. Not "speaker" alone
    # (a loudspeaker): diarization words, "who said what", speaker labels / names, the formats
    (r"diari[sz]+|speaker (labels?|names?|identification|recognition|separation|turns?)|\bspeakers? [1-9]\b|"
     r"who (said|says|spoke|speaks|is speaking|was speaking)\b|chi (parla|ha parlato|ha detto|dice cosa|stava parlando)\b|"
     r"interlocutor|\bparlant[ei]\b|\blocutor[ei]?\b|voice (enrol|print|sample)|impronta vocale|campione (della |di )?voce|"
     r"\.eaf\b|\belan\b|textgrid|\brttm\b|\.qdpx\b|refi-?qda|iramuteq|"
     r"qui parle|locuteurs?|quién habla|hablantes?|wer spricht|sprecher|говорящ|说话人|話者", ("speakers",)),
    # Mail archives, calendar and contact files (the formats are named: "calendar" or "contacts" alone are not enough)
    (r"\.mbox\b|\bmbox\b|\.mbx\b|\.pst\b|\.ost\b|\bpst file|file pst|outlook (data file|archive|pst)|"
     r"archivio (di )?(posta|mail|email)|mail archive|archive (de )?(courrier|mails?)|e-?mail-?archiv|архив почты|邮件存档",
     ("mail_archive", "inspect_file")),
    (r"\.ics\b|\bics file|file ics|icalendar|\bical\b|\.ical\b|\.vcf\b|vcard",
     ("calendar_contacts", "inspect_file")),
    # Digital signatures and time-stamps (the formats or the words for a digital signature, not "signature" alone)
    (r"\.p7m\b|\.p7s\b|\.tsd\b|\.m7m\b|\.tsr\b|\bp7m\b|firma digitale|firme digitali|firmat[oaie] digitalmente|"
     r"digital(ly)? sign|\bcades\b|\bpades\b|\bxades\b|marca temporale|marche temporali|signature (électronique|"
     r"numérique)|firma (electr[oó]nica|digital)\b|digitale signatur|elektronische signatur|qualifizierte signatur|"
     r"электронн\w* подпис|数字签名|电子签名|電子署名", ("digital_signature", "inspect_file")),
    # PEC certified e-mail (Italian): messages, receipts, daticert.xml
    (r"\bpec\b|posta (elettronica )?certificata|daticert|postacert|ricevut[ae] di (accettazione|consegna|avvenuta)|"
     r"avvenuta consegna|certified e-?mail", ("pec_mail", "inspect_file")),
    # PCT (Italian civil e-filing): deposit envelope and receipts
    (r"processo civile telematico|deposito telematico|depositi telematici|busta telematica|datiatto|"
     r"(il|nel|del|al|per il|col) pct\b|\bpct (deposit|filing|envelope)|atto principale",
     ("pct_check", "digital_signature")),
    # Diagrams: draw.io, Mermaid, PlantUML, Graphviz; flowcharts, UML, sequence / class / ER / state diagrams
    (r"\bdiagram|diagramm|diagrama|диаграмм|mermaid|plant ?uml|graphviz|\bdigraph\b|draw\.io|\bdrawio\b|"
     r"diagrams\.net|\.mmd\b|\.puml\b|\.gv\b|flow ?chart|flussogramma|fluxograma|organigram|org ?chart|\buml\b|"
     r"entity.relationship|流程图|时序图|类图|状态图|フローチャート|シーケンス図|クラス図|状態遷移図|er図",
     ("create_diagram", "inspect_file")),
    # Medical images: DICOM, DICOMDIR, NIfTI, NRRD, MetaImage, Analyze; CT / MRI / ultrasound exams; their
    # anonymization ("ct", "rm", "scan" and "anonymize" alone are too common)
    (r"\bdicom|dicomdir|\.dcm\b|\bpacs\b|\bnifti|\.nii\b|\.nii\.gz|\bnrrd\b|\.nhdr\b|\.mha\b|\.mhd\b|metaimage|"
     r"analyze 7\.5|\b(ct|tc|cat)[ -]?(scan|exam|images?|series|slices?)|\bpet[ -]?(scan|exam)|\btac\b|\bmri\b|\bmrt\b|\birm\b|"
     r"risonanz\w* magnetic|resonancia magn|r[ée]sonance magn|resson[aâ]ncia magn|magnetresonanz|tomografi|"
     r"tomograph|ecografi|échographi|ultrasound (image|scan|exam|cine|clip)|ultraschall|ecograf|радиограф|\bкт\b|"
     r"\bмрт\b|\bузи\b|томограф|radiograf|x-ray (image|film)|röntgen|mammogra|mammograf|angiogra|"
     r"(anonymi[sz]|anonimizz|pseudonymi[sz]|de-?identif|anonymis)\w* .{0,40}(dicom|exam|esam|scan|patient|pazient|"
     r"paciente|imag|immagin|study|studi|series|serie|cd)|磁共振|核磁|超声|ct扫描|レントゲン|超音波|断層|ダイコム",
     ("medical_image", "anonymize_dicom", "inspect_file")),
    # Health files: biosignals (EDF/BDF, WFDB / PhysioNet, HL7 aECG) and health records (HL7 v2, FHIR). The French
    # company "EDF" alone does not match: only the extension or "EDF file / EDF+"
    (r"\.edf\b|\bedf\+|\bedf (file|recording|format|data)|\b(file|fichier|archivo|datei|arquivo) edf\b|\.bdf\b|"
     r"\bbdf (file|format)|\bwfdb\b|physionet|mit-bih|\.hea\b|\baecg\b|\bhl7\b|\.hl7\b|\bfhir\b|"
     r"\b(eeg|ecg|ekg|polysomnograph\w*|polisonnograf\w*)\b|elettrocardiogramm|elettroencefalogramm|"
     r"electrocardiogra|electroencefalogra|electroencephalogra|électrocardiogra|électroencéphalogra|"
     r"elektrokardiogramm|elektroenzephalogramm|электрокардиограмм|энцефалограмм|心电图|脑电图|心電図|脳波",
     ("read_health_file", "inspect_file")),
    # Whole-slide images (digital pathology, H&E histology slides): the formats and the words for them
    (r"whole[- ]slide|\bwsi\b|\.svs\b|\.ndpi\b|\.mrxs\b|\.vms\b|\bopenslide|\baperio\b|3dhistech|"
     r"digital patholog|patologia digitale|pathologie num[ée]rique|digitale pathologie|patolog[íi]a digital|"
     r"histolog\w* (slide|image|section)|vetrin\w* (istologic|digital)|istologic\w* (vetrin|immagin|sezion)|"
     r"\bh&e\b|\bh ?& ?e (slide|stain)|ematossilin|hematoxylin|haematoxylin|h[ée]matoxyline|h[äa]matoxylin|"
     r"lame histolog|objekttr[äa]ger|schnittbild|portaobjetos|l[âa]mina histol|病理切片|全切片|病理標本|ホールスライド",
     ("read_slide", "inspect_file")),
    # Italian tax files: FatturaPA e-invoices (.xml / .p7m / zip), SdI, LIPE, daily receipts, F24, CU, 770
    (r"fattur\w* (elettronic|xml|pa\b)|e-?invoice|electronic invoice|fatturapa|\bfpr12\b|\bfpa12\b|\bfsm10\b|"
     r"\.p7m\b|\bsdi\b|sistema di interscambio|codice destinatario|\blipe\b|liquidazion\w* (periodic\w* )?iva|"
     r"corrispettiv|\bf24\b|certificazione unica|\bmodello cu\b|\bcu 20\d\d|\b770\b|agenzia (delle )?entrate|"
     r"entratel|fisconline|facture [ée]lectronique italienne|factura electr[óo]nica italiana|"
     r"italienische e-?rechnung", ("fiscal_files", "inspect_file")),
    # Accounting / bank files: XBRL statements, bank statements and payment files, SAF-T; reconciliation
    (r"\bi?xbrl\b|\.xbrl\b|\besef\b|bilanci[oe] (d.esercizio|xbrl|abbreviat|consolidat|depositat)|"
     r"financial statements?|balance sheet|income statement|stato patrimoniale|conto economico|indici di bilancio|"
     r"financial ratios|jahresabschluss|[ée]tats financiers|camt\.?05[234]|pain\.?00[18]|\bsepa\b|\bmt ?940\b|"
     r"\.sta\b|\.ofx\b|\bofx\b|\.qfx\b|\.qif\b|\bqif\b|\bcbi\b|estratt[oi] (di )?conto|bank statements?|"
     r"kontoauszug|relev[ée] (de compte|bancaire)|extracto (bancario|de cuenta)|extrato banc[áa]rio|\bsaf-?t\b|"
     r"standard audit file|riconciliazione bancaria|bank reconciliation|riconcilia\w* (i )?(movimenti|pagamenti|"
     r"incassi)|reconcil\w* (the |my )?(bank|payments|movements|transactions)|piano dei conti|chart of accounts|"
     r"general ledger|libro giornale|банковск\w* выписк|бухгалтерск\w* баланс|银行对账单|资产负债表|财务报表|"
     r"財務諸表|貸借対照表",
     ("financial_files", "inspect_file")),
    # Graphics formats: SVG and vector drawings, Krita / OpenRaster / GIMP, font files, palettes, icons, GIF / APNG /
    # animated WebP, Lottie, multi-page TIFF, Illustrator / EPS, JPEG XL ("font" alone, "palette" of a UI theme in
    # prose and the "open.ai" domain are left out)
    (r"\bsvgz?\b|\.svgz?\b|vector (graphic|drawing|image|art|illustration)|(disegno|grafica|immagine) vettorial|"
     r"dessin vectoriel|image vectorielle|(gr[aá]fico|dibujo|imagen) vectorial|vektorgrafik|векторн\w* (график|рисун)|"
     r"矢量图|ベクター(画像|グラフィック)|\bkrita\b|\.kra\b|openraster|\.ora\b|\bgimp\b|\.xcf\b|"
     r"\.(ttf|otf|ttc|woff2?)\b|\b(ttf|otf|woff2?)\b|font (file|sample|specimen|sheet|metadata)|typeface|"
     r"\bglyphs?\b|\bglifi\b|file (di )?font|campionario (di )?font|fichier de police|archivo de fuente|"
     r"schriftdatei|файл шрифта|字体文件|フォントファイル|\.(ase|aco|gpl)\b|colou?r palette|palette (file|di colori|de couleurs)|"
     r"tavolozza|paleta de colores|farbpalette|палитр|调色板|カラーパレット|\bswatch(es)?\b|\.icns?\b|\bicns\b|"
     r"\.ico\b|favicon|(app|application|windows|macos|mac) icon|icona (dell'?app|per)|ic[oô]ne (d'application|de l'app)|"
     r"\.gif\b|\bgif\b|\.apng\b|\bapng\b|animated (webp|png)|webp animat|\blottie\b|bodymovin|\.lottie\b|"
     r"\.tiff?\b|\btiff\b|multi-?page tiff?|tiff multipagina|illustrator|(?<!open)\.ai\b(?!/)|\.eps\b|\beps file|"
     r"file eps|encapsulated postscript|\.jxl\b|\bjxl\b|jpe?g ?xl\b",
     ("create_svg", "convert_graphic", "inspect_file")),
    # Legislation XML: Akoma Ntoso, Normattiva / NIR; comparing versions of a law
    (r"akoma ?ntoso|\bakn\b|normattiva|norme ?in ?rete|\burn:nir\b|legaldocml|\.akn\b|"
     r"(versions? of (a|the) (law|statute|act)|versioni (della|di una|delle) legg[ei]|testo vigente|"
     r"multivigente|confronta\w* (la |le |due )?(versioni|legg[ei])|compare (the )?(law|statute)s?\b)|"
     r"gesetzesfassung|version(s)? (de la|d'une) loi|versi[óo]n(es)? de (la|una) ley|"
     r"redakci\w* zakona|法律.{0,4}版本|法令.{0,4}版",
     ("legislation", "inspect_file")),
    # Chord sheets: ChordPro, songbooks, transposing chords, capo, chord diagrams ("chords" alone is too common)
    (r"chordpro|\.cho\b|\.chopro\b|chord ?sheet|chord ?chart|songbook|canzonier|chansonnier|cancionero|liederbuch|"
     r"accordi (del|della|di|per)|trasport\w* (gli )?accordi|transpos\w* (the )?chords|capotast|\bcapo\b|"
     r"chord diagram|diagramm\w* (degli |di )?accordi|grille d'accords|transposer les accords|acordes de|"
     r"akkorde (transponieren|der|für)|аккорды песни|和弦谱|コード譜", ("create_chord_sheet", "inspect_file")),
    # Tablatures: Guitar Pro files, guitar / bass tabs (".gpx" alone is a GPS track: only with Guitar Pro words)
    (r"guitar ?pro|\.gp[345]\b|\.gp\b|tablatur|tablature|intavolatura|tabulatur|табулатур|吉他谱|六线谱|タブ譜|"
     r"\b(guitar|bass|chitarra|basso|guitare|guitarra|gitarren?) ?tabs?\b|\btabs? (for|per|de|für) (guitar|bass|chitarra|"
     r"basso|guitare|guitarra|gitarre)|ascii tab", ("convert_tablature", "inspect_file")),
    # DAW projects: Reaper, Ardour, Audacity, LMMS, Hydrogen, Ableton Live ("hydrogen" alone is chemistry)
    (r"\breaper\b|\.rpp\b|\bardour\b|audacity|\.aup3?\b|\blmms\b|\.mmpz?\b|\.h2song\b|hydrogen (drum|song|project)|"
     r"ableton|\.als\b|\bdaw\b|digital audio workstation|progetto (audio|daw|musicale)|projet (audio|daw)|"
     r"proyecto (de audio|daw)|daw-projekt|музыкальн\w* проект", ("create_daw_project", "inspect_file")),
    # Audio files: tags (ID3...), covers, lyrics, conversions, waveform / spectrogram, playlists, cue sheets, tracker
    # modules (".it" is left out: an Italian domain; "go.mod" is not a module)
    (r"\bid3(v[12](\.\d)?)?\b|\b(audio|mp3|flac|music|song) ?tags?\b|\btag (audio|mp3|id3|musical)|tag (dell'|degli )?(audio|mp3)|"
     r"\bmetadat\w* (audio|mp3|flac|musical|del brano|della canzone|of the (song|track))|copertina (dell'album|del brano|"
     r"della canzone|mp3)|album (art|cover)|cover art|\.(mp3|flac|ogg|oga|opus|m4a|m4b|aiff?|aifc|wav)\b|"
     r"forma d'onda|waveform|spettrogramm|spectrogram|spektrogramm|espectrograma|спектрограмм|频谱图|スペクトログラム|"
     r"wellenform|forme d'onde|\.m3u8?\b|\.pls\b|\.cue\b|cue ?sheet|file cue|\bm3u\b|"
     r"(convert|converti|trasforma|convierte|konvertier)\w* .{0,30}\b(in|to|en|nach|a) (mp3|flac|ogg|opus|wav|aiff|m4a|aac|alac)\b|"
     r"tracker module|modulo tracker|(?<!go)\.mod\b|\.xm\b|\.s3m\b|impulse tracker|fasttracker|protracker|"
     r"scream ?tracker|étiquettes? (id3|audio)|etiquetas? (id3|de audio)|теги (mp3|аудио)|音频标签|タグ編集",
     ("audio_file", "inspect_file")),
    # Source separation (separate_audio): the voice / the instruments of a song taken apart (several languages)
    (r"\b(separ|isol|estra|togli|rimuov|elimin|remov|extract|split|strip|sépar|extrai|supprim|aisl|quit|trenn|"
     r"entfern|isolier)\w* (la |le |il |i |the |a |die |den )?(voc[ei]|parte vocale|cantato|batteria|vocals?|voice|"
     r"singing|drums|voix|voz|stimme|gesang)\b|\bvocal remover|\bacapella\b|\ba cappella (version|track)|"
     r"base (karaoke|strumentale)|versione strumentale|instrumental (version|track)|backing track|"
     r"\b(audio|music|song|track) stems?\b|\b(in|into) stems\b|stem separation|separazione (delle )?(tracce|sorgenti)|"
     r"source separation|\b(stimme|gesang) (trennen|isolieren|entfernen|extrahieren)", ("separate_audio",)),
    # Instruments: SoundFonts, SFZ, FluidSynth auditions
    (r"soundfont|sound font|\.sf[23]\b|\bsf[23] (file|font)|\.sfz\b|\bsfz\b|fluidsynth|banco di suoni|banque de sons",
     ("instrument", "inspect_file")),
    # Word tracked changes, comments and redlines: "revision" / "comment" alone are too common
    (r"tracked? changes?|track changes|revision marks|\bredline|red-?lin(e|ing)|blackline|compare (the )?(two )?"
     r"(versions|drafts|\.?docx|word)|revisioni (di word|tracciate|del documento)|revisioni\b.*\.docx|"
     r"modifiche (tracciate|revisionate|in revisione)|revisione (delle modifiche|tracciata)|"
     r"(confront|compar)\w* (le |due )?(version|bozz)|commenti (di|del|nel) (word|docx|documento)|"
     r"(comments?|commenti) (in|nel|of the|del) [\w.]*\.docx|\.docx\b.*\b(comments?|commenti|revisions?|revisioni)|"
     r"modifications? (suivies|apparentes)|suivi des modifications|control de cambios|cambios (controlados|"
     r"marcados)|änderungen nachverfolgen|nachverfolgte änderungen|änderungsverfolgung|alterações controladas|"
     r"исправлени\w* (в|word)|рецензирован|修订|変更履歴",
     ("word_revisions", "inspect_file")),
    # Pages, Word, OpenDocument documents edited (a new copy): a Pages file named, or an edit of a named document
    (r"\.pages\b|\b(file|documento|documenti|document|documents|fichier|archivo|datei) (di |de |in |from |von )?"
     r"(apple )?pages\b|\bapple pages\b|\b(modific|correggi|cambi|aggiorn|edit|change|fix|update|modifie|corrige|"
     r"cambia|änder|bearbeit)\w* .{0,60}\.(docx?|odt|rtf)\b",
     ("edit_document", "read_file")),
    # PDF redaction and metadata checks ("metadata" alone, "black" alone are too common: with PDF or redaction words)
    (r"\bredact(ed|ion|ions|ing|s)?\b|oscurament|oscurar\w* (i |il |le |la |dati|nomi|testo|parti)|"
     r"(testo|dati|nomi|parti|parte) oscurat|anonimizz\w* (il |un |questo )?pdf|"
     r"omissis|(pdf|documento) (da )?(pulire|ripulire)|(pulisci|ripulisci|sanitiz\w*|sanitis\w*) (il |un |questo )?pdf|"
     r"metadat\w* (del |dei |di |of |of the |in the |du |des |del |im )?(pdf|file pdf)|pdf metadat|"
     r"black ?box(es)? (in|on|over) (the |a |this )?pdf|caviardage|caviard|anonymiser (le |un )?pdf|tachad|"
     r"schwärz|geschwärzt|затирани|затемнени|编校|墨塗り|黒塗り",
     ("pdf_redaction_check", "inspect_file")),
    # Scientific databases: names of the services and of their identifiers ("pdb" alone is also Python's debugger,
    # "gaia" a name, "mast" a ship's mast, "ads" adverts: only with a word of their field)
    (r"\buniprot\w*|swiss-?prot|\btrembl\b|\bncbi\b|\bentrez\b|\bpubmed\b|\bpmid\b|\bgenbank\b|\brefseq\b|"
     r"\bensembl\b|\balphafold\b|\brcsb\b|protein data bank|\bpdb ?(id|ids|entry|entries|code|codes|structure|"
     r"structures)\b|(struttura|structure|estructura|struktur|структур\w*) .{0,25}\bpdb\b|"
     r"\bpdb\b.{0,25}(protein|proteina|protéine|proteína|struttur|structur|estructur|белок)|\bsimbad\b|\bvizier\b|"
     r"\bgaia ?(dr[23]|edr3)\b|\bgaia\b.{0,40}\b(catalog\w*|archiv\w*|parallax\w*|parallass\w*|sources?|"
     r"sorgent\w*|stars?|stelle|étoiles|estrellas|sterne|cone)\b|\bmast\b.{0,40}\b(observ\w*|archiv\w*|hubble|hst|"
     r"jwst|tess|kepler|telescop\w*)|\b(hubble|hst|jwst|tess|kepler)\b.{0,40}\bmast\b|\bstsci\b|\bnasa ?ads\b|"
     r"\badsabs\b|\bbibcode|\bads (search|query|token|abstract)|\barxiv\b|\bsra (run|runs|metadata|accession|study)|"
     r"\b[sed]rr\d{5,}\b|banc[ah] dati (di |delle )?(sequenz|protein|genom)|database (di |delle )?(sequenz|protein|"
     r"genom)|(sequence|protein|genome) database|base de (datos|données) (de )?(secuencias|séquences|proteínas|"
     r"protéines)|catalogo (stellare|astronomico)|star catalog|astronomical catalog|catalogue (stellaire|"
     r"astronomique)|sternkatalog|catálogo (estelar|astronómico)",
     ("science_db",)),
    # Mathematics: equations, calculus, simplification, unit conversions, formulas with powers / roots, arithmetic
    # questions ("solve" / "integrate" / "limite" / "integrale" alone are too common: only with a word of the field)
    (r"\bequations?\b|\bsolve (for [a-z]\b|the (equation|system|inequality)|this (equation|system))|"
     r"system of (linear )?equations|derivative|differentiate|antiderivative|\bintegral (of|from)\b|definite integral|"
     r"indefinite integral|integrate .{0,40}\bd[a-z]\b|\blim_|taylor (series|polynomial|expansion)|maclaurin|power series|"
     r"\blimit (of .{0,40}\b)?(as|when) [a-z] (→|->|tends|approaches|goes)|"
     r"series expansion|simplify (the |this )?(expression|fraction|formula)|factori[sz]e (the |this )?(polynomial|"
     r"expression)|\bpolynomial|quadratic|\broots? of (the |this )?(polynomial|equation|function)|unit conversion|"
     r"convert (units|\d+(\.\d+)? ?[a-z°]+ (to|into) )|equazion|disequazion|sistema (di|lineare di) equazioni|"
     r"risolvi (l'equazione|il sistema|la disequazione|questa equazione)|\bderivat[ae]\b|integrale (di|definit|"
     r"indefinit|doppio|tripl)|\bprimitiva\b|\blimite (di|per|della|del)\b.{0,40}(tende|→|->|infinito)|"
     r"serie di (taylor|potenze|maclaurin)|s[ée]rie de taylor|semplifica\w* (l'|la |questa )?(espressione|frazione)|"
     r"scomponi (in fattori|il polinomio|l'espressione)|"
     r"fattorizz|\bpolinomi|converti\w* \d+(,\d+|\.\d+)? ?[a-z°]+ in |quanto fa \d|"
     r"[ée]quation|in[ée]quation|d[ée]riv[ée]e|int[ée]grale (de |d[ée]finie)|ecuaci[oó]n|inecuaci|\bderivada|"
     r"gleichung|ableitung|grenzwert|taylorreihe|уравнени|производн|интеграл|方程|导数|积分|微分|積分|極限|极限|"
     r"\b\d*[a-z]\s*\^\s*\d|\bsqrt\(|\\frac|\\int\b|\bd/d[a-z]\b|∫|√|"
     r"\b\d+\s*[a-z]\s*[+\-]\s*\d+\s*=\s*-?\d|\b\d+(\.\d+)?\s*[*×÷^]\s*\d+(\.\d+)?\s*(=\s*\?|\?|$)",
     ("math",)),
    # Which agents exist (tools/agent_list_tools.py): asked about the agents themselves, not "agente immobiliare" or a
    # browser's "user agent". Multilingual user-input data
    (r"\b(quanti|quali|che|elenco|elenca|lista)( (altri|sono|sono gli|sono i))? (agenti|specialisti|sotto-?agenti)\b"
     r"(?! (immobiliar|di (commercio|polizia|viaggio|borsa|cambio)|assicurativ|chimic|patogen|segret|atmosferic))|"
     r"\bagenti (hai|disponibili|a (tua|vostra) disposizione)\b|"
     r"\b(which|what|how many)( other)? (agents|specialists|sub-?agents)\b|\blist (of )?(your |the |all )?(agents|specialists)\b|"
     r"\byour (agents|specialists|sub-?agents)\b|\bagents (do you have|you have|available)\b|"
     r"\b(quels|combien d')(\s?)agents\b|\bqu[ée] agentes\b|\bcu[aá]ntos agentes\b|\bwelche agenten\b|"
     r"\bwie viele agenten\b|\bquantos agentes\b|сколько агентов|какие агенты|哪些代理|多少个代理|どのエージェント",
     ("list_agents",)),
    # Jupyter notebooks: the format, Jupyter, or notebook cells ("notebook" alone is also a laptop)
    (r"\.ipynb\b|\bjupyter|\bipython notebook|\bnotebook\b.{0,40}\b(cells?|cella|celle|cellules?|celdas?|zellen?|"
     r"ячейк\w*)|\b(cells?|cella|celle|cellules?|celdas?|zellen?)\b.{0,40}\bnotebook\b",
     ("edit_notebook", "read_file")),
    (r"\btelegram\b|\bdiscord\b|\bsignal\b|\bmatrix\b|\bwhatsapp\b|(sul|al) (mio )?(telefono|cellulare|telefonino)|"
     r"\b(on|to) my (phone|mobile)\b|\bsms\b|auf mein (handy|telefon)|sur mon (téléphone|portable)|"
     r"a mi (móvil|celular|teléfono)|no meu (celular|telemóvel)", ("send_to_phone",)),    # owner's phone (2026-10-23)
    (r"\bmcp\b|model context protocol|connettor[ei]|connectors?\b", ("find_mcp_servers", "add_mcp_server", "mcp_resources")),
    # Artifacts (docs/ARTIFACTS.md): pages kept outside the chat. "pagina" / "page" alone also name a PDF's pages
    (ARTIFACT_WORDS + r"|" + SHOWCASE_WORDS + r"|"
     r"アーティファクト|\bdashboards?\b|cruscott|tableau de bord|panel de control|painel de controle|дашборд|仪表板|"
     r"仪表盘|ダッシュボード|\bpagin[ae] (web|html|interattiv)|\b(web|html|interactive) ?pages?\b|page web|"
     r"p[aá]gina (web|html|interactiva|interativa)|webseite|html-seite|веб-страниц|网页|ウェブページ",
     ("artifact_publish", "artifact_read", "artifact_list")),
    # Readable chart colours (RG-1): colour-blind / contrast words, or a palette named with a chart word
    (r"colou?r[- ]?blind|daltoni\w*|deuteranop\w*|protanop\w*|tritanop\w*|farbenblind|дальтони\w*|色盲|色覚|"
     r"\bpalett[ea]s?\b.{0,40}\b(charts?|graphs?|grafic[oi]|graphiques?|gráficos?|diagramm\w*|dashboards?|"
     r"infogra\w*|leggibil\w*|readab\w*|accessib\w*|contrast\w*)|\b(charts?|graphs?|grafic[oi]|dashboards?|"
     r"infogra\w*)\b.{0,40}\bcontrast\w*|\bcontrast\w*\b.{0,40}\b(charts?|graphs?|grafic[oi]|dashboards?|infogra\w*)\b",
     ("chart_check",)),
    # The PDF toolkit (RG-2): a PDF operation named with the word pdf (either order), or a PDF form / OCR request
    (r"\b(merge|combin\w*|join|split|rotat\w*|watermark\w*|encrypt\w*|decrypt\w*|password|unlock|protect\w*|flatten\w*|"
     r"ocr|searchable|unisc\w*|unir\w*|fond\w*|dividi\w*|separa\w*|ruota\w*|ruot\w*|gira\w*|filigran\w*|cifra\w*|"
     r"critt\w*|decifra\w*|sblocc\w*|protegg\w*|appiattisc\w*|ricercabil\w*|fusionn\w*|diviser|pivot\w*|"
     r"chiffr\w*|d[ée]chiffr\w*|filigrane|zusammenf\w*|teil\w*|dreh\w*|wasserzeichen|verschl\w*|entschl\w*|"
     r"durchsuchbar|combinar|dividir|rotar|girar|marca de agua|cifrar|descifrar)\b.{0,40}\bpdfs?\b|"
     r"\bpdfs?\b.{0,40}\b(merge|split|rotat\w*|watermark\w*|encrypt\w*|decrypt\w*|password|flatten\w*|ocr|"
     r"searchable|unit[oi]|divis[oi]|ruotat\w*|filigran\w*|cifrat\w*|criptat\w*|protett\w*|ricercabil\w*|"
     r"scansionat\w*|scann\w*)\b|"
     r"\b(fill|complet\w*|compil\w*|riempi\w*|rempli\w*|ausf[üu]ll\w*|rellen\w*)\b.{0,40}\b(pdf|form|modul\w*|formulaire|"
     r"formular\w*)\b|\b(form fields?|campi del modulo|campi modulo|pdf form|modulo pdf|formulaire pdf)\b",
     ("pdf_ops", "pdf_info")),
    # Binaries and apps inspected (inspect_binary, RG-12): the programs, the formats with what is read from them,
    # source maps ("binary" / "apk" alone are too common: only with a header / import / string / permission word)
    (r"\breadelf\b|\bobjdump\b|\bapktool\b|androidmanifest|sourcemappingurl|\bsource ?maps?\b|\.js\.map\b|"
     r"mapp[ae] (dei |delle )?sorgent|\b(elf|pe|mach-?o) (binar\w*|header\w*|files?|executables?|sections?)\b|"
     r"\b(binar\w*|executables?|eseguibil\w*|exécutables?|ejecutables?|ausführbar\w*|\.(exe|dll|so|dylib|elf))\b.{0,50}"
     r"\b(headers?|imports?|importa\w*|sections?|sezion\w*|strings|stringhe|symbols|simboli|librer\w* (collegat|"
     r"dinamic))|\b(headers?|imports|importa|sections|sezioni|stringhe|symbols|simboli|librerie)\b.{0,50}"
     r"(\b(eseguibil\w*|executables?|binario|binaries|binari)\b|\.(exe|dll|so|dylib)\b)|binary analysis|analisi (del |dei |di un )?(binari|eseguibil)|analy[sz]\w* (the |this |a |my )?"
     r"(binary|binaries|executable)|\b(apk|aab)\b.{0,50}\b(permess\w*|permissions?|manifest|permisos|"
     r"berechtigung\w*|risorse|resources)|\b(permess\w*|permissions?|manifest) .{0,40}\b(apk|aab)\b",
     ("inspect_binary",)),
]
# An artifact asked for by name (the owner, 2026-11-15: work in artifacts as in the big chat assistants): the tools
# that would make a FILE instead step aside for that turn, so a small local model publishes the artifact
ARTIFACT_INTENT = re.compile(ARTIFACT_WORDS)
ARTIFACT_RIVALS = frozenset({"create_spreadsheet", "create_document", "create_svg", "create_diagram",
                             "compile_latex", "write_file", "text_to_audio", "speak_with_voice"})   # voice: the studio
# Tools offered ONLY through a keyword match (never as a semantic extra): an unrelated request never sees them, so
# its prompt stays byte-identical to the one sent before they existed
KEYWORD_ONLY_TOOLS = frozenset({
    "weather", "create_3d_model", "create_midi", "create_fritzing", "edit_fritzing", "create_geo_file",
    "convert_geo_file", "create_score", "query_sqlite", "edit_sqlite", "convert_photo", "subtitles", "speakers",
    "mail_archive", "calendar_contacts", "create_diagram", "read_health_file", "read_slide", "fiscal_files",
    "financial_files", "create_svg", "convert_graphic", "legislation", "medical_image", "anonymize_dicom",
    "create_chord_sheet", "convert_tablature", "create_daw_project", "audio_file", "instrument", "digital_signature",
    "pec_mail", "pct_check", "word_revisions", "pdf_redaction_check", "science_db", "math", "edit_notebook",
    "remember_where", "recall_where", "list_agents", "check_links", "send_to_phone", "find_mcp_servers", "add_mcp_server",
    "mcp_resources", "investigation", "run_workflow", "edit_document", "artifact_publish", "artifact_read",
    "artifact_list", "sh3d_edit", "separate_audio", "chart_check", "pdf_ops", "pdf_info", "resize_video",
    "inspect_binary"})
# Keyword tools registered only when their setting is on (engine/tools/personal/photo_memory.py): a name is added only
# while the registry has it, so with the setting off the selection (and the sticky list of the chat) is unchanged
OPTIONAL_KEYWORD_TOOLS = [
    # "Remember I put the keys here" (camera on) / "where did I put the keys?": memories with a photo
    (r"ricord\w* (che |dove )?(ho|abbiamo) (messo|lasciato|posato|riposto|nascosto)|dove (ho|avevo|abbiamo) "
     r"(messo|lasciato|posato|riposto|nascosto)|remember (that |where )?(i|we) (put|left|placed|stored|hid)|"
     r"where (did|had) (i|we) (put|leave|place|store|hide)|where i (put|left)",
     ("remember_where", "recall_where")),
    (r"(^|\s)/investigate\b", ("investigation",)),       # the owner's command (engine/agents/modes/investigation_turn.py)
]

# The keyword patterns compiled ONCE: re.search(pattern, ...) looks every pattern up in the re module's cache, which
# the whole engine shares and which drops everything beyond 512 patterns (a re-compilation of the ~100 patterns costs
# ~50 ms, against ~2 ms for the search). The matches of the latest requests are kept too: the selection, its
# essential tools and the tool fit (tool_fit.py) read the same request in one turn.
_COMPILED: dict[str, re.Pattern] = {}
MAX_MATCH_CACHE = 32
_keyword_matches: OrderedDict[tuple[str, int, int], tuple[str, ...]] = OrderedDict()


def compiled(pattern: str) -> re.Pattern:
    """The compiled form of a keyword pattern (compiled at its first use, then reused)."""
    found = _COMPILED.get(pattern)
    if found is None:
        found = _COMPILED[pattern] = re.compile(pattern)
    return found


def keyword_tool_names(lowered_text: str) -> tuple[str, ...]:
    """The tools of the KEYWORD_TOOLS patterns the lower-cased request matches, in table order (each name once)."""
    key = (lowered_text, id(KEYWORD_TOOLS), len(KEYWORD_TOOLS))      # a replaced or extended table: new matches
    found = _keyword_matches.get(key)
    if found is None:
        names: list[str] = []
        for pattern, tool_names in KEYWORD_TOOLS:
            if compiled(pattern).search(lowered_text):
                names += [name for name in tool_names if name not in names]
        found = _keyword_matches[key] = tuple(names)
        while len(_keyword_matches) > MAX_MATCH_CACHE:
            _keyword_matches.popitem(last=False)
    else:
        _keyword_matches.move_to_end(key)
    return found
