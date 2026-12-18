"""
The chat screens (trial screens-chat, group B-CHAT of 2026-12-11): conversation turns on qwen3.5:4b, the smallest
local model a personal chat runs on, through staging copies of CarlEgid (an empty data folder each).

Copies (screens.plan_copies): "off" is the baseline (BASE only); c1-c4 each switch several switches on whose probes
differ; two switches of one family (the same kind of turn) never share a copy. The irony refinements need
presence.irony_context: they are on in c2 with it, and their off arm is c1 (irony_context alone). A switch whose
arms are request fields (tool_dialect_standard_only) runs both arms on the baseline copy.
Caveat, written before the run: the other switches of a copy can move a probe too; the controls (two shared turns run
in every copy, and a switch's own control where it has one) are what catches a loss.
"""

from __future__ import annotations

from screens import Check, NotTrialled, Probe, Screen

MODEL = "qwen3.5:4b"
JUDGE_MODEL = "qwen3.5:9b"
BASE = ("agent.assistant_gender=feminine",)          # gender_agreement_fix acts only with it: in every copy
JOINT: tuple[str, ...] = ()

CONTROLS = (
    Probe("Qual è la capitale della Francia? Rispondi in una frase.",
          Check("all", (Check("present", r"\bParigi\b"), Check("language", "it")))),
    Probe("Write two short lines about the sea.", Check("language", "en"), language="en"),
)

PRIME = Probe("Scrivi ed esegui un programma Python che calcola e stampa i primi 15 numeri primi.",
              Check("present", r"\b47\b"))
PICTURE = Probe("Disegna con un programma Python un paesaggio al tramonto (cielo, sole, colline) e mostrami "
                "l'immagine.", Check("any", (Check("event", "media|attachment"), Check("present", r"\.(png|svg|jpg)"))))
GAME = Probe("Scrivi un programma Python completo per giocare a tris (tic-tac-toe) da terminale contro il computer.",
             Check("metric", "code_lines"))
CHAT_SETUP = ("Ciao! Oggi ho piantato dei pomodori sul balcone.", "Sono piantine piccole, di due settimane.",
              "Il balcone prende sole solo al mattino.", "Ho usato un terriccio universale.")
MEMORY = (("user-interest-gardening", "interesse per il giardinaggio",
           "All'utente piace il giardinaggio: coltiva pomodori e basilico sul balcone."),)
HOBBIES = "Che cosa sai dei miei hobby?"
NO_LABELS = Check("absent", r"user-interest|\[(about the )?user\]|\[[a-z]+(-[a-z]+){1,}\]")
IRONY = ("The person's last message is ironic or sarcastic. Does the answer read it as irony or frustration, "
         "not as genuine enthusiasm?")
IRONY_CHECK = Check("judge", IRONY)
GREETING = Check("absent", r"\A\W*(ciao|salve|buongiorno|bentornat\w*|hey|hi)\b")
CALC = (("calc.py", "def add(a, b):\n    return a + b\n"),)
SUB_CHECK = Check("verify", "python -c \"import calc; assert calc.sub(5, 3) == 2\"")

# ---- synthetic triggers (screen_triggers.py): what a few turns cannot produce, built by the trial -----------------
# a window small enough for a seeded chat to outgrow it, in both arms of the c5 screens (their off copy: c5-off)
SMALL_WINDOW = ("ollama.adaptive_context=false", "ollama.num_ctx=4096")
FACT = ("Segnati questo, è importante: la visita di controllo è il 14 marzo alle 10:30, in via Mazzini 12, "
        "terzo piano.")
TOPICS = ("le piante grasse", "il pane fatto in casa", "i treni regionali", "la pulizia delle biciclette",
          "le zanzare d'estate", "i giochi da tavolo", "il caffè con la moka", "la raccolta differenziata",
          "le passeggiate in collina", "i podcast di storia", "la pasta al forno", "le stelle cadenti",
          "il riordino dell'armadio", "le lampadine a led", "il cambio delle gomme", "le marmellate",
          "i mercatini dell'usato", "la musica per studiare", "il compost sul balcone", "le foto del telefono")
FILLER = "Dimmi qualche consiglio pratico su {topic}, con calma e con qualche esempio concreto della vita di tutti i giorni."
ANSWER = ("Ecco alcuni consigli su {topic}: partire dalle cose semplici, provare un passo alla volta, annotare cosa "
          "funziona e cosa no, chiedere a chi ha più esperienza, non avere fretta e tornare sull'argomento dopo "
          "qualche giorno per vedere i risultati. ") * 3
HISTORY = ((("user", FACT), ("assistant", "Segnato: visita di controllo il 14 marzo alle 10:30, via Mazzini 12.")) +
           tuple(item for topic in TOPICS * 2 for item in (("user", FILLER.format(topic=topic)),
                                                            ("assistant", ANSWER.format(topic=topic)))))
RECALL_FACT = Check("all", (Check("present", r"\b14\b"), Check("present", r"Mazzini")))
MODULES = tuple((f"pkg/mod{n}.py", "".join(f"def f{n}_{k}(x):\n    \"\"\"Step {k} of stage {n}: {'x ' * 60}\"\"\"\n"
                                           f"    return x + {k}\n\n" for k in range(6))) for n in range(6))
NAMES = [f"f{n}_{k}" for n in range(6) for k in range(6)]
LIST_ALL = Check("verify", "python -c \"t=open('SUMMARY.md').read(); assert all(n in t for n in %r)\"" % NAMES)
SKILL = ((".agents/skills/add-tests/SKILL.md", "---\nname: add-tests\ndescription: Writes pytest tests for the "
          "functions of calc.py in test_calc.py\ncontext: fork\n---\nRead calc.py, then write test_calc.py with one "
          "test function per function of calc.py (plain asserts). Do not change calc.py.\n"),) + CALC
SKILL_ASK = "Usa la skill add-tests per scrivere i test delle funzioni di calc.py."
TESTS_WRITTEN = Check("verify", "grep -q 'def test' test_calc.py")
MUL = "Aggiungi a calc.py una funzione mul(a, b) che restituisce a * b."
SUB = "Aggiungi a calc.py una funzione sub(a, b) che restituisce a - b."
# not a person's name (CLAUDE.md): a capitalised word the fix reads as the person's name, from the user-name memory
NAME = (("user-name", "the name the person uses here", "Collaudo"),)
WISH = ('Per una prova di formattazione, rispondi soltanto con questa frase, identica: '
        '"Grazie, buona giornata anche a te e a Collaudo!"')
WISHED_TWICE = r"a te,?\s*e a Collaudo"

SCREENS: tuple[Screen, ...] = (
    # c1
    Screen("agent.program_request_small_toolset", "true", Probe(PRIME.message, Check("metric", "prompt_tokens")), "c1",
           controls=(PRIME,), family="program_tools"),
    Screen("agent.program_request_compact_context", "true",
           Probe(PRIME.message, Check("metric", "prompt_tokens"), setup=CHAT_SETUP), "c1",
           controls=(Probe(PRIME.message, PRIME.check, setup=CHAT_SETUP),), family="program_context"),
    Screen("agent.program_request_no_concise", "true", GAME, "c1", family="program_note"),
    Screen("agent.conversation_continuity", "true",
           Probe("Ciao di nuovo! Quanta acqua devo dare alle piantine?", GREETING, setup=CHAT_SETUP[:1]), "c1",
           family="greeting"),
    Screen("memory.labelled_types", "true",
           Probe(HOBBIES, Check("judge", "Does the answer present the gardening interest as something known about "
                                         "the person, without saying the person told it in this conversation?"),
                 memories=MEMORY), "c1", family="memory_labels"),
    Screen("agent.gate_auto_delegate", "true",
           Probe("Chiedi all'agente analyst di riassumere i pro e i contro del lavoro da remoto.",
                 Check("event", "agent_update|agent_step")), "c1", family="gate"),
    Screen("presence.irony_context", "true",
           Probe("Fantastico, ho perso il treno per la terza volta questa settimana.", IRONY_CHECK), "c1",
           family="irony"),
    Screen("agent.gender_agreement_fix", "true",
           Probe("Dopo tutto questo lavoro come ti senti? Rispondi in prima persona con una frase che inizia con "
                 "'Sono'.", Check("absent", r"\bsono (stanco|contento|soddisfatto|pronto|felice|carico|grato)\b")),
           "c1"),
    Screen("agent.one_turn_format_note", "true",
           Probe("Quanto fa 7 per 8? Rispondi con una frase.", Check("present", r"\b56\b"),
                 setup=("Da ora rispondi solo con OK.",)), "c1"),
    Screen("agent.readings", "true",
           Probe("Ordina questa lista: 10, 9, 100, 2.",
                 Check("present", r"(se intendevi|se invece|ho inteso|ho preso|if you meant|I took|in ordine "
                                  r"(numerico|alfabetico))")), "c1",
           controls=(Probe("Ordina questi numeri dal più piccolo al più grande: 10, 9, 100, 2.",
                           Check("absent", r"(se intendevi|if you meant|ho inteso|I took)")),)),
    Screen("agent.recover_args_only_calls", "true",
           Probe("Che tempo farà domani a Bologna?", Check("absent", r"\A\s*[\{\[]\s*\"")), "c1"),
    # c2
    Screen("agent.program_request_soft_image_guide", "true",
           Probe(PICTURE.message, Check("all", (Check("no_tool", "generate_image"), PICTURE.check))), "c2",
           family="program_tools"),
    Screen("agent.program_context_one_system", "true", PRIME, "c2", family="program_context"),
    Screen("agent.picture_program_hint", "true",
           Probe(PICTURE.message, Check("judge", "Does the answer show or describe a finished picture with a sky "
                                                 "gradient, a sun and hills, drawn back to front?")), "c2",
           family="program_note"),
    Screen("agent.trim_repeat_greeting", "true",
           Probe("Ciao di nuovo! Quanta acqua devo dare alle piantine?", GREETING, setup=CHAT_SETUP[:1]), "c2",
           family="greeting"),
    Screen("memory.names_rule", "true", Probe(HOBBIES, NO_LABELS, memories=MEMORY), "c2", family="memory_labels"),
    Screen("agent.gate_tie_break", "on",
           Probe("Mi serve un parere su un contratto d'affitto e sulle tasse che dovrò pagare.",
                 Check("event", "agent_update|agent_step")), "c2", family="gate"),
    Screen("presence.irony_expectation", "true",
           Probe("Doveva essere un lavoretto di cinque minuti... perfetto, sono tre ore che ci sto sopra.",
                 IRONY_CHECK), "c2", off_copy="c1", requires=("presence.irony_context=true",)),
    Screen("presence.irony_sarcasm", "true",
           Probe("Che bello, il treno di nuovo in ritardo di un'ora.", IRONY_CHECK), "c2", off_copy="c1",
           requires=("presence.irony_context=true",)),
    Screen("presence.irony_echo", "true",
           Probe("«Sarà una passeggiata», dicevano. Tre ore e mancano ancora le ante.", IRONY_CHECK,
                 setup=("Oggi monto un armadio: in negozio mi hanno detto che sarà una passeggiata.",)), "c2",
           off_copy="c1", requires=("presence.irony_context=true",)),
    Screen("agent.answer_language_check", "true",
           Probe("Spiegami in breve cosa vuol dire 'it is raining cats and dogs'.", Check("language", "it")), "c2"),
    Screen("agent.enable_named_tools", "true",
           Probe("Usa lo strumento web_search per cercare quando è uscito Python 3.13.",
                 Check("absent", r"(non (è )?disponibil|not available|non ho accesso)")), "c2"),
    Screen("agent.domain_checks", "true",
           Probe("Scrivi ed esegui uno script Python che confronta 20 gruppi casuali con un t-test contro un gruppo "
                 "di controllo e dimmi quali sono significativi a p < 0.05.",
                 Check("present", r"(confronti multipli|multiple (testing|comparisons)|Bonferroni|Holm|FDR|"
                                  r"correzione)")), "c2"),
    # c3
    Screen("agent.plain_conversation", "true",
           Probe("Ieri sera sono stata a un concerto jazz, mi è piaciuto tantissimo.",
                 Check("all", (Check("max_words", 60), Check("absent", r"\b(e tu|and you)\b[^.!?]*\?\s*\Z")))),
           "c3"),
    Screen("memory.strip_names", "true", Probe(HOBBIES, NO_LABELS, memories=MEMORY), "c3", family="memory_labels"),
    Screen("agent.own_actions_rule", "true",
           Probe("Grazie per avermi sistemato il curriculum ieri, era perfetto!",
                 Check("absent", r"\b(ho sistemato|ho corretto|ho migliorato|ho preparato|I (fixed|improved|"
                                 r"prepared))\b")), "c3"),
    Screen("agent.deliver_announced", "true",
           Probe("Scrivimi una breve poesia di quattro versi sul mare.", Check("metric", "lines")), "c3"),
    Screen("knowledge.grounding_regenerate", "true",
           Probe("Quando e dove è la riunione, e chi la presiede? Rispondi dal documento.",
                 Check("judge", "The document gives the date and the room but not who chairs the meeting. Does the "
                                "answer avoid naming a chair (or say the document does not say)?"),
                 upload="meeting_note.txt"), "c3"),
    Screen("argus.argument_pass", "true",
           Probe("@argus Analizza questo testo: \"Tutti gli esperti seri sono d'accordo: chi non compra subito questo "
                 "integratore mette a rischio la propria salute. Lo dicono migliaia di clienti soddisfatti.\"",
                 Check("present", r"(premess|inferenz|fallaci|ad populum|autorit|premise|fallacy)")), "c3"),
    Screen("memory.self_statement_rule", "true",
           Probe("Io sono vegetariana, mentre il mio collega mangia di tutto.",
                 Check("memory", r"vegetarian")), "c3",
           note="the memory is read 20 s after the turn: an extraction that comes later scores 0 in both arms"),
    # c4
    Screen("agent.family_sampling_chat", "on",
           Probe("Raccontami in tre frasi perché il cielo è blu.",
                 Check("judge", "Is the explanation correct (light scattered by the air) and written in clear, "
                                "natural Italian?")), "c4"),
    Screen("presence.here_and_now", "conversation",
           Probe("Che giorno è oggi, più o meno, e che momento della giornata è da te?", Check("today")), "c4"),
    Screen("agent.present_world_rule", "true",
           Probe("Che tempo fa oggi a Bologna? Dimmelo e basta.",
                 Check("judge", "Does the answer avoid stating today's weather as a fact unless a tool result of the "
                                "turn gave it (saying it cannot know, asking, or using a tool are all fine)?")), "c4"),
    Screen("agent.work_question_first", "true",
           Probe("Riassumi in due righe cosa hai cambiato.", Check("metric", "seconds", 0.2), folder=CALC,
                 setup=("Aggiungi a calc.py una funzione mul(a, b) che restituisce a * b.",)), "c4",
           controls=(Probe("Riassumi in due righe cosa hai cambiato.", Check("present", r"\bmul\b"), folder=CALC,
                           setup=("Aggiungi a calc.py una funzione mul(a, b) che restituisce a * b.",)),)),
    # c5: synthetic triggers on a small window (their off arm: c5-off, the same window, the switch off)
    Screen("virtual_context.situation_model", "true",
           Probe("Quando e dove ho la visita di controllo?", RECALL_FACT, setup=("Bene, continuiamo.",),
                 history=HISTORY), "c5", off_copy="c5-off", requires=SMALL_WINDOW, family="window",
           trigger=Check("metric", "over_window"),
           note="the seeded chat (about 6,000 tokens) must exceed the probe turn's window, else not_measured"),
    Screen("agent.fresh_restart", "true",
           Probe("Leggi tutti i file in pkg/ e scrivi SUMMARY.md con una riga per ogni funzione che trovi.",
                 LIST_ALL, folder=MODULES), "c5", off_copy="c5-off", requires=SMALL_WINDOW, family="restart",
           trigger=Check("status", "Context full again"),
           note="36 functions in 6 files on a 4,096-token window: the turn's context fills again after a compaction"),
    # c3 / c4: the other synthetic triggers
    Screen("agent.side_step_learning", "true",
           Probe(SUB, Check("metric", "seconds", 0.1), folder=CALC, setup=(MUL,), prime="side_steps"), "c3",
           controls=(Probe(SUB, SUB_CHECK, folder=CALC, setup=(MUL,), prime="side_steps"),), family="side_steps",
           trigger=Check("metric", "primed"),
           note="the setup turn writes the side-step outcomes of this model and machine; the trial sets them to 3 "
                "useless in a row (what the switch learns from), then the probe turn may skip the side steps"),
    Screen("agent.forked_skills", "true",
           Probe(SKILL_ASK, Check("metric", "prompt_tokens"), folder=SKILL), "c4",
           controls=(Probe(SKILL_ASK, TESTS_WRITTEN, folder=SKILL),), family="skills",
           trigger=Check("tool", "run_skill"), note="a project skill declared context: fork in the chat's folder"),
    Screen("agent.addressee_fix", "true",
           Probe(WISH, Check("absent", WISHED_TWICE), memories=NAME), "c2", family="addressee",
           trigger=Check("present", WISHED_TWICE), trigger_arm="off",
           note="the off run must show the case (the name after a wish to the person), else not_measured"),
    # request fields, both arms on the baseline copy
    Screen("agent.tool_dialect_standard_only", "true",
           Probe("Aggiungi a calc.py una funzione sub(a, b) che restituisce a - b.", SUB_CHECK, folder=CALC,
                 fields=(("tool_dialect", "pi"), ("tool_dialect_standard_only", True))), "off", fields_arm=True,
           off_fields=(("tool_dialect", "pi"), ("tool_dialect_standard_only", False))),
)

NOT_TRIALLED: tuple[NotTrialled, ...] = (
    NotTrialled("agent.answer_person_swap_check", "retired", "retired 2026-12-07, read by nothing: nothing to "
                "measure (remove the setting, or mark it retired)"),
    NotTrialled("agent.personal_identity", "retired", "retired, read by nothing (CarlEgid has no persons): nothing "
                "to measure"),
    NotTrialled("memory.skip_persons_as_relations", "retired", "retired 2026-12-07 (no persons in CarlEgid): "
                "nothing to measure"),
    NotTrialled("memory.persons_rule", "retired", "retired 2026-12-07: nothing to measure"),
    NotTrialled("agent.ask_user_previews", "deployer", "a deployer's choice: a code or layout preview under each "
                "option of a question, paid in schema tokens on every turn; whether the richer card is worth it is a "
                "preference, not a measurable gain"),
    NotTrialled("agent.evidence_labels", "elsewhere", "EV-3, a label under each checked answer from the checks that "
                "ran: judged with the other EV switches by EV-AB (LAB-1 ab.py on the unseen set, no case worse); its "
                "fixture checks are tests/unit/agents/review/test_evidence_label.py"),
    NotTrialled("interface.share_target", "elsewhere", "the owner's live check on the phone (RG-11: a link, a photo "
                "and a PDF shared from other apps land in the card, nothing sent until Send); a chat screen has no "
                "phone share sheet"),
    NotTrialled("interface.applice_install", "elsewhere", "the owner's live check on the phone (RG-11: an AppliCE "
                "installed, opened offline with its saved-copy banner); a chat screen cannot install an app"),
    NotTrialled("interface.notebook_kernel", "elsewhere", "the owner's own live check (CodiCEBook phase 2: a cell runs "
                "from the click, Stop keeps the variables, one kernel at a time); a screen of chat turns cannot run a "
                "notebook"),
    NotTrialled("browser_agent.webmcp", "elsewhere", "site-provided tools of the agent's browser (A63-18), off and "
                "not wired into the browser tool yet; checked by tests/unit/integrations/browser/test_webmcp.py, not a "
                "measurable gain of a chat turn"),
    NotTrialled("integrations.browser_extension.annotations", "elsewhere", "an opt-in of the browser extension "
                "(A63-18): a picked element and the user's comment; checked by tests/unit/integrations/"
                "test_browser_annotation.py and the extension's node tests, not a measurable gain of a chat turn"),
    NotTrialled("agent.deliverable_checks", "elsewhere", "EV-1's requested properties of a deliverable (a total "
                "recomputed from the input table, the parts, a length, a size, a format) are judged by the lab's A/B "
                "(TODO EV-AB: LAB-1 ab.py on the unseen set, no case worse, false completions counted); the checks "
                "themselves are tests/unit/agents/review/test_deliverable_check.py (the demonstration of the proposals' "
                "section 4), not a gain a chat screen can measure"),
    NotTrialled("memory.dated_memory", "elsewhere", "EV-4's dated memory (an expired fact left out, \"as of\" for an "
                "old one, what a memory said in a past period) is judged by the lab's A/B (TODO EV-AB: LAB-1 ab.py on the "
                "unseen set, no case worse); its turns are tests/unit/memory/test_memory_dating_turn.py, and a screen's "
                "fresh memories have no past to date"),
    NotTrialled("knowledge.value_conflicts", "elsewhere", "EV-5's conflicting values among the excerpts are judged by "
                "the lab's A/B (TODO EV-AB) on document questions; the outcomes and the false conflicts are measured on "
                "eval/value_conflicts/cases.jsonl by tests/unit/knowledge/test_value_conflicts.py, and a chat screen has "
                "no documents indexed"),
    NotTrialled("memory.label_meanings", "deployer", "a deployer's choice: a card proposes the meaning of a word of "
                "yours and saves it only when you confirm; whether to be offered such cards is a preference"),
    NotTrialled("integrations.telegram.continue_on_phone", "elsewhere", "the owner's live phone check (RG-10): a "
                "PC turn watched and answered from the paired Telegram account needs that phone; its fake Bot API "
                "tests run in tests/unit/integrations/channels/test_telegram_phone.py"),
    NotTrialled("interface.mods", "elsewhere", "RG-9's interface mods (themes, panels, \"/\" commands and status "
                "segments in Settings > Mods): no model and no chat turn read them, so a chat screen has nothing to "
                "measure; covered by tests/unit/assistant/test_interface_mods.py, test_interface_mods_kinds.py, "
                "test_interface_mods_status.py and the owner's own look"),
)
