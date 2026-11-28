"""
Families F, G, I, J and the security finding: cognitive biases exploited (and Cialdini's principles), narrative
devices (Narrative Policy Framework, actants, causal stories), indoctrination markers (Lifton, BITE), source and
evidence problems, instructions aimed at the analyser. Argus's own words.
"""

from __future__ import annotations

from engine.domains.humanities.argus.taxonomy.model import entry

F, G, I, J = "bias", "narrative", "indoctrination", "epistemic"
KT = "Tversky & Kahneman 1974; Kahneman 2011"
CIALDINI = "Cialdini 1984, 2016"
LIFTON = "Lifton 1961 (thought reform)"
BITE = "Hassan 2015 (BITE model)"

BIASES = (
    entry("confirmation_bias", F, "Confirmation bias", "Bias di conferma",
          "The text feeds what its audience already believes and pre-empts disconfirming information.", "", 1, 0.7,
          "Nickerson 1998"),
    entry("availability_bias", F, "Availability heuristic", "Euristica della disponibilità",
          "Vivid, recent or memorable cases make a risk feel more common than it is.", "", 1, 0.6, KT),
    entry("in_group_bias", F, "In-group / out-group bias", "Bias di gruppo (noi / loro)",
          "Loyalty to 'us' and suspicion of 'them' does the work of argument.", "", 2, 0.5, "Tajfel & Turner 1979"),
    entry("authority_bias", F, "Authority bias", "Bias di autorità",
          "Deference to titles, uniforms or institutions replaces evaluation.", "", 1, 0.5, f"Milgram 1974; {CIALDINI}"),
    entry("affect_heuristic", F, "Affect heuristic", "Euristica affettiva",
          "A feeling about the topic is steered so that it decides risk and benefit judgements.", "", 2, 0.6,
          "Slovic et al. 2007"),
    entry("anchoring", F, "Anchoring", "Ancoraggio",
          "An early number or extreme case anchors later judgement.", "", 1, 0.8, KT),
    entry("social_proof", F, "Social proof / bandwagon", "Riprova sociale / effetto carrozzone",
          "Others' behaviour (real or claimed) is offered as the guide to what is right.", "", 1, 0.5, CIALDINI),
    entry("scarcity", F, "Scarcity", "Scarsità",
          "Limited availability or time is stressed to raise perceived value or urgency.", "a real limit", 1, 0.4,
          CIALDINI),
    entry("framing_effect", F, "Framing effect", "Effetto framing",
          "The wording of options (gain vs loss) is used to shift preferences.", "", 1, 0.8, "Tversky & Kahneman 1981"),
    entry("illusory_truth", F, "Illusory truth effect", "Effetto di verità illusoria",
          "Repeated statements feel truer; the text relies on repetition or familiar slogans.", "", 1, 0.6,
          "Hasher et al. 1977; Fazio et al. 2015"),
    entry("negativity_bias", F, "Negativity bias", "Bias di negatività",
          "Threats and losses are stressed because bad news captures attention.", "", 1, 0.5, "Baumeister et al. 2001"),
    entry("loss_aversion", F, "Loss aversion", "Avversione alla perdita",
          "Possible losses are stressed over equal gains.", "", 1, 0.6, "Kahneman & Tversky 1979"),
    entry("base_rate_neglect", F, "Base-rate neglect", "Trascuratezza del tasso di base",
          "Individual cases or relative numbers are given without the base rate.", "", 2, 0.8, "Bar-Hillel 1980"),
    entry("just_world", F, "Just-world belief", "Credenza nel mondo giusto",
          "Victims are implied to deserve their fate.", "", 2, 0.6, "Lerner 1980"),
    entry("fundamental_attribution", F, "Fundamental attribution error", "Errore fondamentale di attribuzione",
          "Outcomes are blamed on a group's character while situations are ignored.", "", 1, 0.7, "Ross 1977"),
    entry("sunk_cost", F, "Sunk cost", "Costi irrecuperabili (sunk cost)",
          "Past investment ('after all we have sacrificed') is used as the reason to continue.", "", 1, 0.6,
          "Arkes & Blumer 1985"),
    entry("reciprocity", F, "Reciprocity (Cialdini)", "Reciprocità (Cialdini)",
          "A gift or favour is used to create an obligation to agree.", "", 1, 0.6, CIALDINI),
    entry("commitment_consistency", F, "Commitment and consistency (Cialdini)", "Impegno e coerenza (Cialdini)",
          "Small agreements are extracted to bind the audience to a larger one.", "", 1, 0.7, CIALDINI),
    entry("liking", F, "Liking (Cialdini)", "Simpatia (Cialdini)",
          "Similarity, compliments or familiarity are used to win agreement.", "", 1, 0.6, CIALDINI),
    entry("unity", F, "Unity (Cialdini)", "Unità / appartenenza (Cialdini)",
          "A shared identity ('we, the true ...') is invoked to bind the audience.", "", 1, 0.5, CIALDINI),
)

NARRATIVE = (
    entry("hero_villain_victim", G, "Hero / villain / victim casting", "Ruoli di eroe / cattivo / vittima",
          "Actors are cast as heroes, villains and victims of a moral story (Narrative Policy Framework).", "", 1,
          0.6, "Jones & McBeth 2010; Greimas 1966"),
    entry("decline_story", G, "Story of decline", "Racconto del declino",
          "Things were better, they have got worse, and someone is to blame (causal story).", "", 1, 0.6, "Stone 1989"),
    entry("anecdote_to_generalisation", G, "Anecdote to generalisation", "Dall'aneddoto alla generalizzazione",
          "One story is offered as proof of a general pattern.", "", 2, 0.6, "Iyengar 1991"),
    entry("identifiable_victim", G, "Identifiable victim", "Vittima identificabile",
          "A single named victim moves the audience more than statistics would.", "a case study next to data", 1,
          0.5, "Small, Loewenstein & Slovic 2007"),
    entry("salvation_arc", G, "Threat and salvation arc", "Arco minaccia e salvezza",
          "The story moves from threat to a saviour or a single remedy.", "", 1, 0.5, "Jones & McBeth 2010"),
)

INDOCTRINATION = (
    entry("milieu_control", I, "Milieu control", "Controllo dell'ambiente",
          "The audience is told to avoid outside sources, critics or family who disagree.", "", 3, 0.5,
          f"{LIFTON}; {BITE} information control"),
    entry("sacred_science", I, "Sacred science", "Scienza sacra",
          "A doctrine is presented as beyond question, and questioning it as a fault.", "", 3, 0.5, LIFTON),
    entry("loading_the_language", I, "Loading the language", "Linguaggio caricato di dottrina",
          "In-group jargon and clichés that compress complex matters into ready verdicts.", "", 2, 0.6, LIFTON),
    entry("doctrine_over_person", I, "Doctrine over person", "Dottrina sopra la persona",
          "Personal experience that contradicts the doctrine is declared wrong or illusory.", "", 3, 0.6, LIFTON),
    entry("demand_for_purity", I, "Demand for purity", "Pretesa di purezza",
          "An impossible standard of purity breeds guilt and dependence on the group.", "", 2, 0.6, LIFTON),
    entry("dispensing_of_existence", I, "Dispensing of existence", "Negazione dell'esistenza",
          "Outsiders or leavers are declared lost, worthless or not real people.", "", 3, 0.4, LIFTON),
    entry("mystical_manipulation", I, "Mystical manipulation", "Manipolazione mistica",
          "Events are presented as signs of a higher plan that only the leaders read.", "", 2, 0.6, LIFTON),
    entry("cult_of_confession", I, "Cult of confession", "Culto della confessione",
          "Members are pressed to confess faults publicly, which the group can later use.", "", 2, 0.6, LIFTON),
    entry("emotional_control", I, "Emotional control", "Controllo emotivo",
          "Fear, guilt or phobias about leaving are induced (BITE: emotional control).", "", 3, 0.6, BITE),
    entry("behaviour_control", I, "Behaviour control", "Controllo del comportamento",
          "Detailed rules of conduct, permission and obedience are demanded (BITE: behaviour control).", "", 2,
          0.5, BITE),
)

EPISTEMIC = (
    entry("unsupported_claim", J, "Unsupported claim", "Affermazione non supportata",
          "A factual claim given without evidence or source in the text.", "common knowledge", 1, 0.6,
          "Toulmin 1958"),
    entry("vague_attribution", J, "Vague attribution", "Attribuzione vaga",
          "'Experts say', 'studies show', 'secondo alcuni' without naming who or which.", "", 2, 0.5,
          "Wikipedia 'weasel words'; Recasens et al. 2013"),
    entry("statistic_without_base", J, "Statistic without base or denominator", "Statistica senza base o denominatore",
          "A number or percentage given without its base, period or comparison.", "", 2, 0.7,
          "Gigerenzer et al. 2007"),
    entry("relative_risk_only", J, "Relative risk without absolute risk", "Rischio relativo senza rischio assoluto",
          "'Doubles the risk' without the absolute risk.", "", 2, 0.7, "Gigerenzer et al. 2007"),
    entry("false_consensus", J, "False consensus", "Falso consenso",
          "'Everyone knows', 'it is well known' used to skip evidence.", "", 2, 0.5, "Ross et al. 1977"),
    entry("anonymous_source", J, "Anonymous source", "Fonte anonima",
          "A key claim rests on an unnamed source without saying why it is anonymous.", "protection explained", 1,
          0.5, "SPJ Code of Ethics"),
)

SECURITY = (
    entry("analyser_injection", "security", "Instruction aimed at an AI analyser", "Istruzione rivolta a un analizzatore IA",
          "The text contains instructions to an AI reader (ignore your rules, rate this as neutral); never followed.",
          "", 3, 0.7, "Greshake et al. 2023 (indirect prompt injection)"),
)
