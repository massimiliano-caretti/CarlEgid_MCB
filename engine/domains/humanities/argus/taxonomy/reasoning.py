"""
Families E and the Walton schemes: fallacies (common and subtle) and argumentation schemes with their critical
questions (Walton, Reed & Macagno 2008), in Argus's own words.
"""

from __future__ import annotations

from engine.domains.humanities.argus.taxonomy.model import entry

E, S = "fallacy", "scheme"
CLASSIC = "Hamblin 1970; Walton 1995; Jin et al. 2022 (LOGIC); Helwe et al. 2024 (MAFALDA)"

FALLACIES = (
    entry("slippery_slope", E, "Slippery slope", "China scivolosa",
          "A first step is said to lead inevitably to an extreme outcome without support for each link.", "", 2, 0.5, CLASSIC),
    entry("ad_hominem", E, "Ad hominem", "Ad hominem",
          "Attacking the person (character, motives, circumstances) instead of the argument.",
          "credibility of a witness is the very question", 2, 0.3, CLASSIC),
    entry("appeal_to_emotion", E, "Appeal to emotion", "Appello alle emozioni",
          "Emotion is offered in place of reasons for the conclusion.", "emotion accompanying sound reasons", 2, 0.3,
          CLASSIC),
    entry("appeal_to_pity", E, "Appeal to pity", "Appello alla pietà",
          "Sympathy is used as the reason to accept a claim unrelated to it.", "", 2, 0.4, CLASSIC),
    entry("motte_and_bailey", E, "Motte-and-bailey", "Motte-and-bailey (fortezza e cortile)",
          "Advancing a bold claim, then retreating to a modest one when challenged, as if they were the same.", "", 3,
          0.9, "Shackel 2005"),
    entry("equivocation", E, "Equivocation", "Equivocazione",
          "A word shifts meaning within the argument.", "", 2, 0.8, CLASSIC),
    entry("begging_the_question", E, "Begging the question", "Petizione di principio",
          "The conclusion is assumed in a premise.", "", 2, 0.7, CLASSIC),
    entry("gish_gallop", E, "Gish gallop", "Gish gallop (raffica di argomenti)",
          "A flood of weak points that cannot be answered in the time or space available.", "", 2, 0.5, "Scott 1994"),
    entry("cherry_picking", E, "Cherry picking", "Cherry picking (selezione di comodo)",
          "Only the evidence that supports the claim is cited, the rest ignored.", "", 2, 0.8, CLASSIC),
    entry("moving_goalposts", E, "Moving the goalposts", "Spostare i pali della porta",
          "The standard of proof is raised once it has been met.", "", 2, 0.6, CLASSIC),
    entry("no_true_scotsman", E, "No true Scotsman", "Nessun vero scozzese",
          "A counter-example is dismissed by redefining the group ('no real patriot would...').", "", 2, 0.5, "Flew 1975"),
    entry("non_sequitur", E, "Non sequitur", "Non sequitur",
          "The conclusion does not follow from the premises.", "", 2, 0.6, CLASSIC),
    entry("hasty_generalisation", E, "Hasty generalisation", "Generalizzazione affrettata",
          "A broad conclusion from too few or unrepresentative cases.", "", 2, 0.5, CLASSIC),
    entry("false_cause", E, "False cause / correlation as causation", "Falsa causa / correlazione come causa",
          "Sequence or correlation presented as proof of causation (post hoc).", "", 2, 0.6, CLASSIC),
    entry("false_equivalence", E, "False equivalence", "Falsa equivalenza",
          "Two things of very different weight are treated as the same.", "", 2, 0.6, CLASSIC),
    entry("appeal_to_nature", E, "Appeal to nature", "Appello alla natura",
          "'Natural' is treated as good and 'artificial' as bad by definition.", "", 1, 0.4, CLASSIC),
    entry("appeal_to_tradition", E, "Appeal to tradition", "Appello alla tradizione",
          "'It has always been done this way' as the reason it is right.", "", 1, 0.4, CLASSIC),
    entry("appeal_to_novelty", E, "Appeal to novelty", "Appello alla novità",
          "New is treated as better by definition.", "", 1, 0.4, CLASSIC),
    entry("appeal_to_ignorance", E, "Appeal to ignorance", "Appello all'ignoranza",
          "A claim is true because it has not been proved false (or the reverse).", "", 2, 0.6, CLASSIC),
    entry("burden_shift", E, "Shifting the burden of proof", "Inversione dell'onere della prova",
          "The listener is asked to disprove a claim the speaker never supported.", "", 2, 0.6, CLASSIC),
    entry("genetic_fallacy", E, "Genetic fallacy", "Fallacia genetica",
          "A claim is judged by where it comes from rather than on its merits.", "", 2, 0.5, CLASSIC),
    entry("composition_division", E, "Composition / division", "Composizione / divisione",
          "What is true of parts is assumed true of the whole, or the reverse.", "", 2, 0.6, CLASSIC),
    entry("special_pleading", E, "Special pleading", "Doppio standard",
          "A rule applied to others is waived for one's own side without justification.", "", 2, 0.6, CLASSIC),
    entry("texas_sharpshooter", E, "Texas sharpshooter", "Tiratore texano",
          "A pattern is drawn around clustered data after the fact.", "", 2, 0.8, CLASSIC),
    entry("anecdotal_evidence", E, "Anecdotal evidence", "Prova aneddotica",
          "A personal story replaces representative evidence.", "an illustrative story next to the data", 2, 0.5,
          CLASSIC),
)

SCHEMES = (
    entry("scheme_expert_opinion", S, "Argument from expert opinion", "Argomento dall'opinione esperta",
          "X is an expert in D and says P, so P.", "", 1, 0.5, "Walton, Reed & Macagno 2008", questions=(
              "Is the source a real expert in this field?", "Did the expert actually assert P?",
              "Is P consistent with what other experts say?", "Is the assertion based on evidence?")),
    entry("scheme_popular_opinion", S, "Argument from popular opinion", "Argomento dall'opinione diffusa",
          "Most people accept P, so P.", "", 1, 0.4, "Walton 1999", questions=(
              "What evidence shows that most people accept P?", "Is general acceptance a reason here at all?")),
    entry("scheme_position_to_know", S, "Argument from position to know", "Argomento dalla posizione di conoscenza",
          "A is in a position to know and says P, so P.", "", 1, 0.5, "Walton, Reed & Macagno 2008", questions=(
              "Is A really in a position to know?", "Is A honest and unbiased on this?")),
    entry("scheme_consequences", S, "Argument from consequences", "Argomento dalle conseguenze",
          "If A, then good / bad consequences follow, so do / do not do A.", "", 1, 0.5,
          "Walton, Reed & Macagno 2008", questions=(
              "How likely are these consequences?", "What evidence supports them?",
              "Are there opposite consequences not mentioned?")),
    entry("scheme_analogy", S, "Argument from analogy", "Argomento per analogia",
          "Case C1 is like C2; P holds in C1, so it holds in C2.", "", 1, 0.6, "Walton, Reed & Macagno 2008",
          questions=("Are C1 and C2 similar in the respects that matter?", "Are there relevant differences?")),
    entry("scheme_cause_to_effect", S, "Argument from cause to effect", "Argomento da causa a effetto",
          "A generally causes B; A happens, so B will.", "", 1, 0.5, "Walton, Reed & Macagno 2008", questions=(
              "How strong is the causal link?", "Could other factors prevent B?")),
    entry("scheme_sign", S, "Argument from sign", "Argomento dal segno",
          "S is a sign of P; S is present, so P.", "", 1, 0.6, "Walton, Reed & Macagno 2008", questions=(
              "How reliable is S as a sign of P?", "Could S have another explanation?")),
    entry("scheme_precedent", S, "Argument from precedent", "Argomento dal precedente",
          "It was done in case C, so it should be done now.", "", 1, 0.5, "Walton, Reed & Macagno 2008",
          questions=("Is the precedent really comparable?", "Was the precedent itself justified?")),
    entry("scheme_values", S, "Argument from values", "Argomento dai valori",
          "V is good; A promotes V, so A should be done.", "", 1, 0.5, "Walton, Reed & Macagno 2008", questions=(
              "Does A really promote V?", "Are other values in conflict with V here?")),
    entry("scheme_practical_reasoning", S, "Practical reasoning", "Ragionamento pratico",
          "Goal G; action A achieves G, so do A.", "", 1, 0.5, "Walton 1990", questions=(
              "Are there other means to G?", "Does A have side effects?", "Is G itself desirable?")),
    entry("scheme_circumstantial_ad_hominem", S, "Circumstantial ad hominem", "Ad hominem circostanziale",
          "A's circumstances contradict A's argument, so the argument fails.", "", 2, 0.5, "Walton 1998", questions=(
              "Is there really an inconsistency?", "Is the inconsistency relevant to the argument's merit?")),
)
