"""
The inference kinds of the argument pass (arguments.py, argus.argument_pass): how an argument tries to get from its
premises to its conclusion, the checks a careful reader puts to each kind, the catalogue ids its failures are, and a
contrastive pair (one flawed, one sound) per kind, in Argus's own words.

SCIENCE: fallacies are failed inferences, visible only once the argument is laid out (Hamblin 1970; Walton 1995);
each argumentation scheme carries critical questions that expose its weak links (Walton, Reed & Macagno 2008).
Classifiers that see the argument's FORM with its content abstracted away find fallacies better than those that read
the surface (Jin et al. 2022, LOGIC: structure-aware masking); contrasting a flawed case with a sound one of the same
kind helps a model tell them apart (Sourati et al. 2023, case-based reasoning; Lei & Huang 2024, logical structure
trees). The night run of 2026-11-20 showed the surface reading of the fast pass missing exactly these: circular
reasoning 0 of 6, straw man 0 of 7, relevance 1 of 10, false authority 1 of 8.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Inference:
    name: str
    what: str                       # how the step from premises to conclusion is meant to work
    checks: tuple[str, ...]         # the questions it must survive
    failures: tuple[str, ...]       # catalogue ids of its failures
    flawed: str                     # a short flawed example
    sound: str                      # a sound example of the same kind


INFERENCES: tuple[Inference, ...] = (
    Inference("generalisation", "from some cases to all or most",
              ("how many cases, and are they representative?", "is one story standing in for the data?",
               "is a property of the parts carried to the whole (or back)?"),
              ("hasty_generalisation", "anecdotal_evidence", "anecdote_to_generalisation", "composition_division",
               "cherry_picking"),
              "My two neighbours from that town are rude, so people from there are rude.",
              "In a random sample of 2,000 residents, 61% reported X, so most residents probably experience X."),
    Inference("cause", "from A before or with B to A causes B",
              ("is there more than sequence or correlation?", "are other causes left out?",
               "is every link of a chain of consequences supported?"),
              ("false_cause", "causal_oversimplification", "slippery_slope", "consequential_oversimplification"),
              "Crime rose after the new mayor arrived, so the mayor caused it.",
              "Trials with a control group showed the drug lowers blood pressure."),
    Inference("authority", "from someone says P to P",
              ("is the source an expert in THIS field, and named?", "do the other experts agree?",
               "is the title or fame borrowed from another field?"),
              ("appeal_to_authority", "testimonial", "false_expertise"),
              "A famous footballer says the vaccine is dangerous, so it is.",
              "The national statistics office reports unemployment at 7%, in its quarterly survey."),
    Inference("popularity", "from many believe or do P to P is true or right",
              ("does the number of believers bear on the truth of P?",),
              ("appeal_to_popularity",),
              "Millions already use it, so it must work.",
              "Most users rated the app easy to use, so it is probably easy to use (a claim about users' experience)."),
    Inference("analogy", "from A is like B to what holds of B holds of A",
              ("are A and B alike in the respect that matters?", "are things of very different weight equated?"),
              ("false_equivalence", "scheme_analogy"),
              "Taxing sugar is no different from banning books.",
              "Both bridges use the same steel and design, so the stress test of one informs the other."),
    Inference("attack on the arguer", "from something about the person to their claim is wrong",
              ("does the trait, past or company of the person bear on THIS claim?",
               "is the claim answered by pointing at the critic's own faults (you too)?"),
              ("ad_hominem", "guilt_by_association", "appeal_to_hypocrisy", "name_calling", "questioning_reputation"),
              "He failed his exams at school, so his tax proposal is nonsense.",
              "The witness was paid by the defendant, so her testimony needs independent support."),
    Inference("choice", "from only these options to pick ours",
              ("are there really only these options?", "are the options exclusive?"),
              ("false_dilemma",),
              "Either you support this law or you want children to suffer.",
              "The bridge is closed today and tomorrow; you can take the ferry or drive around the lake."),
    Inference("meaning", "from words and definitions to the conclusion",
              ("does a key word keep the same meaning throughout?",
               "does a premise only restate the conclusion in other words?",
               "is a counter-example dismissed by redefining the group?"),
              ("equivocation", "begging_the_question", "no_true_scotsman", "motte_and_bailey"),
              "This book is true because it says it is the word of truth.",
              "By the rules of the league, a team with 3 losses cannot qualify; we have 4, so we cannot qualify."),
    Inference("restating the opponent", "from the opponent's view (as told) to the view is wrong",
              ("would the opponents recognise this as their view?",
               "is a weaker or extreme version attacked instead of what they said?"),
              ("straw_man",),
              "My opponent wants safer roads, so he wants to ban all cars.",
              "My opponent proposes a 30 km/h limit in the centre; the cost is longer trips, which I think too high."),
    Inference("relevance", "from a premise to a conclusion it should support",
              ("does the premise bear on the conclusion at all?", "is the subject changed to another issue?",
               "does a feeling (fear, pity, anger) stand in for the reasons?"),
              ("red_herring", "whataboutism", "appeal_to_emotion", "appeal_to_pity", "fear_appeal", "non_sequitur"),
              "Why worry about pollution when there are wars in the world?",
              "The factory's emissions exceed the legal limit three times over, so it should be fined."),
    Inference("tradition, nature or novelty", "from old / natural / new to good",
              ("does age, naturalness or novelty bear on whether it is good or true?",),
              ("appeal_to_tradition", "appeal_to_nature", "appeal_to_novelty"),
              "It is natural, so it cannot harm you.",
              "This herb has been tested in three trials and lowered nausea, so it may help."),
    Inference("burden of proof", "from not disproved to true (or the reverse)",
              ("who made the claim, and did they support it?", "is absence of proof taken as proof?"),
              ("appeal_to_ignorance", "burden_shift", "moving_goalposts"),
              "No one has proved ghosts do not exist, so they exist.",
              "Three independent searches found no trace, so the leak is unlikely in this section."),
)

KINDS: tuple[str, ...] = tuple(item.name for item in INFERENCES) + ("other",)
FAILURE_IDS: tuple[str, ...] = tuple(dict.fromkeys(fid for item in INFERENCES for fid in item.failures))


def checklist() -> str:
    """The kinds with their checks, failure ids and contrastive pair: the body of the argument prompt."""
    lines = []
    for item in INFERENCES:
        lines.append(f"- {item.name} ({item.what}). Checks: {' '.join(item.checks)} Failures: "
                     f"{', '.join(item.failures)}.\n  FLAWED: \"{item.flawed}\"  SOUND: \"{item.sound}\"")
    return "\n".join(lines)
