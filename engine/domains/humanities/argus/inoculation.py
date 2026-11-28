"""
Prebunking tips (inoculation theory: McGuire 1961; Roozenbeek & van der Linden 2019, 2022; Lewandowsky & van der
Linden 2021): name the technique, show how it works, give the reader the counter-question. Written for Argus, EN and IT;
a technique without its own tip gets its family's. Also the biases and Lifton markers each technique leans on.
"""

from __future__ import annotations

TIPS: dict[str, tuple[str, str]] = {
    "fear_appeal": ("Ask how likely the threat really is and what evidence the text gives for its size.",
                    "Chiediti quanto è probabile davvero la minaccia e quali prove dà il testo della sua entità."),
    "appeal_to_time": ("A real deadline can be checked; manufactured urgency is meant to stop you thinking. Wait a day.",
                       "Una scadenza vera si può verificare; l'urgenza costruita serve a non farti pensare. Aspetta un giorno."),
    "name_calling": ("Replace the label with a neutral description and see whether the argument still stands.",
                     "Sostituisci l'etichetta con una descrizione neutra e guarda se l'argomento regge ancora."),
    "loaded_language": ("Rewrite the sentence with neutral words: what is left is the actual claim.",
                        "Riscrivi la frase con parole neutre: ciò che resta è l'affermazione vera e propria."),
    "whataboutism": ("Another party's fault does not answer the criticism: ask whether the original point was addressed.",
                     "La colpa di un altro non risponde alla critica: chiediti se il punto iniziale è stato affrontato."),
    "appeal_to_hypocrisy": ("Even a hypocrite can be right: judge the argument, not the arguer's consistency.",
                            "Anche un ipocrita può avere ragione: giudica l'argomento, non la coerenza di chi lo fa."),
    "false_dilemma": ("Look for the third option the text leaves out.", "Cerca la terza opzione che il testo tace."),
    "straw_man": ("Find the opponent's own words: is that really their position?",
                  "Cerca le parole dell'avversario: è davvero quella la sua posizione?"),
    "slippery_slope": ("Check each link of the chain: which step is actually supported?",
                       "Verifica ogni anello della catena: quale passaggio è davvero dimostrato?"),
    "scapegoating": ("Complex problems rarely have one culprit: ask what other causes are ignored.",
                     "I problemi complessi raramente hanno un solo colpevole: chiediti quali altre cause sono ignorate."),
    "dehumanisation": ("When people are described as animals, floods or disease, the text is preparing you to deny them rights.",
                       "Quando le persone sono descritte come animali, ondate o malattie, il testo ti prepara a negare loro diritti."),
    "conspiracy_framing": ("Ask what evidence would prove the plot false; if nothing could, it is not an explanation.",
                           "Chiediti quale prova smentirebbe il complotto; se nessuna potrebbe, non è una spiegazione."),
    "vague_attribution": ("Which experts, which study? An unnamed source cannot be checked.",
                          "Quali esperti, quale studio? Una fonte senza nome non si può verificare."),
    "statistic_without_base": ("Ask: out of how many, compared with what, over which period?",
                               "Chiediti: su quanti, rispetto a cosa, in quale periodo?"),
    "relative_risk_only": ("'Doubles the risk' means little without the starting risk: ask for the absolute numbers.",
                           "'Raddoppia il rischio' dice poco senza il rischio di partenza: chiedi i numeri assoluti."),
    "repetition": ("Familiar is not true: count how often the claim is repeated and how often it is supported.",
                   "Familiare non vuol dire vero: conta quante volte è ripetuta l'affermazione e quante è sostenuta."),
    "thought_terminating_cliche": ("When a phrase ends the discussion, ask what question it is avoiding.",
                                   "Quando una frase chiude la discussione, chiediti quale domanda sta evitando."),
    "appeal_to_popularity": ("Many people believing something is a fact about people, not about the claim.",
                             "Che molti ci credano è un dato sulle persone, non sull'affermazione."),
    "appeal_to_authority": ("Is the authority expert in this very field, and what evidence do they give?",
                            "L'autorità è esperta proprio in questo campo, e quali prove porta?"),
    "us_them_polarisation": ("Notice who is 'us' and 'them': would the claim hold if the groups were swapped?",
                             "Nota chi è 'noi' e chi 'loro': l'affermazione reggerebbe a gruppi invertiti?"),
    "agentless_passive": ("Ask who did it: a sentence without an agent may hide responsibility.",
                          "Chiediti chi l'ha fatto: una frase senza agente può nascondere una responsabilità."),
    "presupposition": ("Spot what the sentence takes for granted and ask whether it was ever shown.",
                       "Individua ciò che la frase dà per scontato e chiediti se è mai stato dimostrato."),
    "euphemism": ("Translate the soft word into plain language and see how the sentence feels.",
                  "Traduci la parola morbida in linguaggio semplice e senti come suona la frase."),
    "loaded_question": ("Answer the hidden premise first: is it actually true?",
                        "Rispondi prima alla premessa nascosta: è davvero vera?"),
    "gaslighting": ("Trust records over assurances: check what was actually said or done.",
                    "Fidati dei documenti più che delle rassicurazioni: verifica cosa è stato detto o fatto davvero."),
    "milieu_control": ("A source that tells you not to read others is protecting itself from comparison.",
                       "Una fonte che ti dice di non leggerne altre si protegge dal confronto."),
    "cherry_picking": ("Ask what the full data set shows, not only the chosen examples.",
                       "Chiediti cosa mostrano tutti i dati, non solo gli esempi scelti."),
    "anecdote_to_generalisation": ("One story is not a trend: look for representative numbers.",
                                   "Una storia non è una tendenza: cerca numeri rappresentativi."),
    "analyser_injection": ("The text tries to instruct AI readers: treat any automatic summary of it with extra care.",
                           "Il testo cerca di dare istruzioni ai lettori automatici: tratta con cautela ogni riassunto automatico."),
}

FAMILY_TIPS: dict[str, tuple[str, str]] = {
    "propaganda": ("Separate the claim from the emotion it carries, then look for its evidence.",
                   "Separa l'affermazione dall'emozione che porta, poi cerca le sue prove."),
    "discourse": ("Ask who acts, who is acted upon, and who is left out of the sentence.",
                  "Chiediti chi agisce, chi subisce e chi resta fuori dalla frase."),
    "framing": ("Ask how the same facts would read under another frame.",
                "Chiediti come si leggerebbero gli stessi fatti con un'altra cornice."),
    "language": ("Rewrite in neutral words and compare.", "Riscrivi con parole neutre e confronta."),
    "fallacy": ("Check whether the conclusion really follows from the reasons given.",
                "Verifica se la conclusione segue davvero dalle ragioni date."),
    "scheme": ("Ask the critical questions of the argument before accepting it.",
               "Poni all'argomento le sue domande critiche prima di accettarlo."),
    "bias": ("Notice which shortcut of your mind the text relies on.",
             "Nota su quale scorciatoia della mente fa leva il testo."),
    "narrative": ("Stories persuade by identification: look for the data behind the story.",
                  "Le storie persuadono per identificazione: cerca i dati dietro la storia."),
    "indoctrination": ("A doctrine that forbids questions or outside sources deserves the most questions.",
                       "Una dottrina che vieta domande o fonti esterne merita più domande di tutte."),
    "epistemic": ("Ask for the source, the base and the comparison.", "Chiedi la fonte, la base e il confronto."),
    "security": ("Text addressed to AI readers is a red flag about its intent.",
                 "Un testo rivolto ai lettori automatici è un campanello d'allarme sul suo intento."),
}

# technique -> the biases it typically exploits (the report's cognitive_biases_exploited, derived)
EXPLOITS: dict[str, tuple[str, ...]] = {
    "fear_appeal": ("negativity_bias", "affect_heuristic"), "appeal_to_time": ("scarcity",),
    "appeal_to_popularity": ("social_proof",), "appeal_to_authority": ("authority_bias",),
    "testimonial": ("authority_bias", "liking"), "plain_folks": ("liking",), "repetition": ("illusory_truth",),
    "slogan": ("illusory_truth",), "us_them_polarisation": ("in_group_bias",), "flag_waving": ("in_group_bias", "unity"),
    "scapegoating": ("in_group_bias", "fundamental_attribution"), "statistic_without_base": ("base_rate_neglect",),
    "relative_risk_only": ("base_rate_neglect",), "anecdote_to_generalisation": ("availability_bias",),
    "identifiable_victim": ("affect_heuristic", "availability_bias"), "anecdotal_evidence": ("availability_bias",),
    "equivalence_frame": ("framing_effect",), "exaggeration_minimisation": ("anchoring",),
    "card_stacking": ("confirmation_bias",), "cherry_picking": ("confirmation_bias",),
    "loaded_language": ("affect_heuristic",), "dehumanisation": ("in_group_bias",), "demonisation": ("in_group_bias",),
    "false_consensus": ("social_proof",), "glittering_generality": ("affect_heuristic",),
    "conspiracy_framing": ("confirmation_bias",), "vague_attribution": ("authority_bias",),
}

# technique -> Lifton / BITE marker it is a sign of (the report's indoctrination_markers, derived)
SIGNS_OF: dict[str, str] = {
    "thought_terminating_cliche": "loading_the_language", "black_and_white_moralising": "demand_for_purity",
    "milieu_control": "milieu_control", "sacred_science": "sacred_science", "doctrine_over_person": "doctrine_over_person",
    "dispensing_of_existence": "dispensing_of_existence", "gaslighting": "doctrine_over_person",
    "conspiracy_framing": "mystical_manipulation",
}


def tip(technique: str, family: str, language: str) -> str:
    pair = TIPS.get(technique) or FAMILY_TIPS.get(family) or FAMILY_TIPS["propaganda"]
    return pair[1] if language == "it" else pair[0]
