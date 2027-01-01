"""
Validated free rating scales: items, response options, scoring with the published cut-offs, citations.

Only scales whose licence allows free clinical use are built in; the item texts are the published English versions
(the professional uses an official translation when the patient answers in another language: the scoring is the
same). Answers are OPTION INDICES (0 = the first option); every option carries its points, so scales whose options
are not 0..n (AUDIT items 9-10, WHO-5) score correctly.

score(scale, answers) returns the total, the severity band, whether the screening cut-off is reached, the risk items
answered above zero (PHQ-9 item 9), the cluster rule of PCL-5 and the shaded-box rule of the ASRS screener. A scale
with unanswered items is NOT totalled (no proration): the missing items are listed instead.

from_table(rows, columns, ...) reads one respondent's answers from a questionnaire export (REDCap / LimeSurvey CSV
or Excel already turned into rows): a cell may hold the option index, the points or the option label.
"""

from __future__ import annotations

from dataclasses import dataclass, field

FREQUENCY_2W = (("Not at all", 0), ("Several days", 1), ("More than half the days", 2), ("Nearly every day", 3))
PCL_OPTIONS = (("Not at all", 0), ("A little bit", 1), ("Moderately", 2), ("Quite a bit", 3), ("Extremely", 4))
ASRS_OPTIONS = (("Never", 0), ("Rarely", 1), ("Sometimes", 2), ("Often", 3), ("Very often", 4))
WHO5_OPTIONS = (("At no time", 0), ("Some of the time", 1), ("Less than half of the time", 2),
                ("More than half of the time", 3), ("Most of the time", 4), ("All of the time", 5))
AUDIT_FREQUENCY = (("Never", 0), ("Less than monthly", 1), ("Monthly", 2), ("Weekly", 3), ("Daily or almost daily", 4))
AUDIT_YES_NO = (("No", 0), ("Yes, but not in the last year", 2), ("Yes, during the last year", 4))


@dataclass(frozen=True)
class Item:
    text: str
    options: tuple[tuple[str, int], ...]
    risk: str = ""                         # a risk category when answered above zero ("suicide")


@dataclass(frozen=True)
class Scale:
    key: str
    name: str
    construct: str
    instruction: str
    items: tuple[Item, ...]
    bands: tuple[tuple[int, int, str], ...]      # (low, high, label) on the total
    cutoff: int | None                           # screening cut-off on the total (>=)
    cutoff_meaning: str
    citation: str
    licence: str
    higher_is_better: bool = False
    multiplier: int = 1                          # WHO-5: raw x 4 = percentage score
    loinc: str = ""                              # LOINC code of the total (FHIR export)
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def max_total(self) -> int:
        return sum(max(points for _label, points in item.options) for item in self.items) * self.multiplier


def _items(texts, options, risk: dict[int, str] | None = None) -> tuple[Item, ...]:
    return tuple(Item(text, options, (risk or {}).get(i, "")) for i, text in enumerate(texts))


PHQ9 = Scale(
    "phq9", "Patient Health Questionnaire-9 (PHQ-9)", "depressive symptoms",
    "Over the last 2 weeks, how often have you been bothered by any of the following problems?",
    _items((
        "Little interest or pleasure in doing things",
        "Feeling down, depressed, or hopeless",
        "Trouble falling or staying asleep, or sleeping too much",
        "Feeling tired or having little energy",
        "Poor appetite or overeating",
        "Feeling bad about yourself - or that you are a failure or have let yourself or your family down",
        "Trouble concentrating on things, such as reading the newspaper or watching television",
        "Moving or speaking so slowly that other people could have noticed? Or the opposite - being so fidgety or "
        "restless that you have been moving around a lot more than usual",
        "Thoughts that you would be better off dead or of hurting yourself in some way"), FREQUENCY_2W,
        {8: "suicide"}),
    ((0, 4, "minimal"), (5, 9, "mild"), (10, 14, "moderate"), (15, 19, "moderately severe"), (20, 27, "severe")),
    10, "possible major depression (sensitivity and specificity 88 % at >= 10 in the validation study)",
    "Kroenke K, Spitzer RL, Williams JBW. The PHQ-9: validity of a brief depression severity measure. J Gen Intern "
    "Med 2001;16:606-613.",
    "Pfizer: no permission required to reproduce, translate, display or distribute.",
    loinc="44261-6",
    notes=("Any answer above 0 on item 9 needs an immediate risk assessment by the professional.",))

GAD7 = Scale(
    "gad7", "Generalized Anxiety Disorder-7 (GAD-7)", "anxiety symptoms",
    "Over the last 2 weeks, how often have you been bothered by the following problems?",
    _items((
        "Feeling nervous, anxious, or on edge",
        "Not being able to stop or control worrying",
        "Worrying too much about different things",
        "Trouble relaxing",
        "Being so restless that it is hard to sit still",
        "Becoming easily annoyed or irritable",
        "Feeling afraid, as if something awful might happen"), FREQUENCY_2W),
    ((0, 4, "minimal"), (5, 9, "mild"), (10, 14, "moderate"), (15, 21, "severe")),
    10, "possible generalised anxiety disorder (sensitivity 89 %, specificity 82 % at >= 10 in the validation study)",
    "Spitzer RL, Kroenke K, Williams JBW, Loewe B. A brief measure for assessing generalized anxiety disorder: the "
    "GAD-7. Arch Intern Med 2006;166:1092-1097.",
    "Pfizer: no permission required to reproduce, translate, display or distribute.",
    loinc="70274-6")

WHO5 = Scale(
    "who5", "WHO-5 Well-Being Index", "subjective well-being",
    "Please indicate for each of the five statements which is closest to how you have been feeling over the last "
    "two weeks.",
    _items((
        "I have felt cheerful and in good spirits",
        "I have felt calm and relaxed",
        "I have felt active and vigorous",
        "I woke up feeling fresh and rested",
        "My daily life has been filled with things that interest me"), WHO5_OPTIONS),
    ((0, 28, "likely depression - assessment indicated"), (29, 50, "poor well-being - screen for depression"),
     (51, 100, "no indication of poor well-being")),
    None, "a percentage score <= 50 suggests screening for depression; <= 28 is likely depression",
    "Topp CW, Oestergaard SD, Soendergaard S, Bech P. The WHO-5 Well-Being Index: a systematic review of the "
    "literature. Psychother Psychosom 2015;84:167-176.",
    "Psychiatric Research Unit, Mental Health Centre North Zealand: free to use without permission.",
    higher_is_better=True, multiplier=4,
    notes=("Percentage score = raw score x 4 (0-100); higher means better well-being.",))

AUDIT = Scale(
    "audit", "Alcohol Use Disorders Identification Test (AUDIT)", "alcohol use",
    "Questions about the use of alcoholic beverages during the past year (one drink = one standard drink).",
    (Item("How often do you have a drink containing alcohol?",
          (("Never", 0), ("Monthly or less", 1), ("2 to 4 times a month", 2), ("2 to 3 times a week", 3),
           ("4 or more times a week", 4))),
     Item("How many drinks containing alcohol do you have on a typical day when you are drinking?",
          (("1 or 2", 0), ("3 or 4", 1), ("5 or 6", 2), ("7, 8, or 9", 3), ("10 or more", 4))),
     Item("How often do you have six or more drinks on one occasion?", AUDIT_FREQUENCY),
     Item("How often during the last year have you found that you were not able to stop drinking once you had "
          "started?", AUDIT_FREQUENCY),
     Item("How often during the last year have you failed to do what was normally expected from you because of "
          "drinking?", AUDIT_FREQUENCY),
     Item("How often during the last year have you needed a first drink in the morning to get yourself going after "
          "a heavy drinking session?", AUDIT_FREQUENCY),
     Item("How often during the last year have you had a feeling of guilt or remorse after drinking?", AUDIT_FREQUENCY),
     Item("How often during the last year have you been unable to remember what happened the night before because "
          "you had been drinking?", AUDIT_FREQUENCY),
     Item("Have you or someone else been injured as a result of your drinking?", AUDIT_YES_NO),
     Item("Has a relative or friend or a doctor or another health worker been concerned about your drinking or "
          "suggested you cut down?", AUDIT_YES_NO)),
    ((0, 7, "zone I - low risk: alcohol education"), (8, 15, "zone II - hazardous: simple advice"),
     (16, 19, "zone III - harmful: simple advice, brief counselling and monitoring"),
     (20, 40, "zone IV - possible dependence: referral for diagnostic evaluation and treatment")),
    8, "hazardous or harmful alcohol use",
    "Babor TF, Higgins-Biddle JC, Saunders JB, Monteiro MG. AUDIT: The Alcohol Use Disorders Identification Test. "
    "Guidelines for Use in Primary Care, 2nd ed. World Health Organization, 2001 (WHO/MSD/MSB/01.6a).",
    "World Health Organization: free to use (no permission needed for clinical use).",
    loinc="75624-7")

PCL5 = Scale(
    "pcl5", "PTSD Checklist for DSM-5 (PCL-5)", "post-traumatic stress symptoms",
    "In the past month, how much were you bothered by:",
    _items((
        "Repeated, disturbing, and unwanted memories of the stressful experience?",
        "Repeated, disturbing dreams of the stressful experience?",
        "Suddenly feeling or acting as if the stressful experience were actually happening again (as if you were "
        "actually back there reliving it)?",
        "Feeling very upset when something reminded you of the stressful experience?",
        "Having strong physical reactions when something reminded you of the stressful experience (for example, heart "
        "pounding, trouble breathing, sweating)?",
        "Avoiding memories, thoughts, or feelings related to the stressful experience?",
        "Avoiding external reminders of the stressful experience (for example, people, places, conversations, "
        "activities, objects, or situations)?",
        "Trouble remembering important parts of the stressful experience?",
        "Having strong negative beliefs about yourself, other people, or the world (for example, having thoughts "
        "such as: I am bad, there is something seriously wrong with me, no one can be trusted, the world is "
        "completely dangerous)?",
        "Blaming yourself or someone else for the stressful experience or what happened after it?",
        "Having strong negative feelings such as fear, horror, anger, guilt, or shame?",
        "Loss of interest in activities that you used to enjoy?",
        "Feeling distant or cut off from other people?",
        "Trouble experiencing positive feelings (for example, being unable to feel happiness or have loving feelings "
        "for people close to you)?",
        "Irritable behavior, angry outbursts, or acting aggressively?",
        "Taking too many risks or doing things that could cause you harm?",
        "Being \"superalert\" or watchful or on guard?",
        "Feeling jumpy or easily startled?",
        "Having difficulty concentrating?",
        "Trouble falling or staying asleep?"), PCL_OPTIONS, {15: "self-destructive behaviour"}),
    ((0, 32, "below the provisional cut-off"), (33, 80, "at or above the provisional cut-off")),
    33, "provisional PTSD: confirm with a structured clinical interview (cut-off range 31-33)",
    "Weathers FW, Litz BT, Keane TM, Palmieri PA, Marx BP, Schnurr PP. The PTSD Checklist for DSM-5 (PCL-5). "
    "National Center for PTSD, 2013. Bovin MJ et al. Psychol Assess 2016;28:1379-1391.",
    "U.S. National Center for PTSD: public domain.",
    notes=("Cluster rule: an item rated >= 2 (Moderately) is endorsed; B (items 1-5) >= 1, C (6-7) >= 1, "
           "D (8-14) >= 2, E (15-20) >= 2.",))

ASRS = Scale(
    "asrs", "Adult ADHD Self-Report Scale v1.1 screener (ASRS Part A)", "adult ADHD symptoms",
    "Over the past 6 months, how often:",
    _items((
        "How often do you have trouble wrapping up the final details of a project, once the challenging parts have "
        "been done?",
        "How often do you have difficulty getting things in order when you have to do a task that requires "
        "organization?",
        "How often do you have problems remembering appointments or obligations?",
        "When you have a task that requires a lot of thought, how often do you avoid or delay getting started?",
        "How often do you fidget or squirm with your hands or feet when you have to sit down for a long time?",
        "How often do you feel overly active and compelled to do things, like you were driven by a motor?"),
        ASRS_OPTIONS),
    ((0, 24, "total (descriptive only: the screening rule is the shaded-box count)"),),
    None, "4 or more shaded answers: symptoms highly consistent with adult ADHD, further investigation warranted",
    "Kessler RC, Adler L, Ames M, et al. The World Health Organization Adult ADHD Self-Report Scale (ASRS). "
    "Psychol Med 2005;35:245-256.",
    "World Health Organization: the screener is distributed free of charge for clinical and research use.",
    notes=("Shaded boxes: items 1-3 at Sometimes or more, items 4-6 at Often or more.",))

SCALES: dict[str, Scale] = {s.key: s for s in (PHQ9, GAD7, WHO5, AUDIT, PCL5, ASRS)}
PCL5_CLUSTERS = {"B": (range(0, 5), 1), "C": (range(5, 7), 1), "D": (range(7, 14), 2), "E": (range(14, 20), 2)}
ASRS_THRESHOLDS = (2, 2, 2, 3, 3, 3)


def get(key: str) -> Scale:
    scale = SCALES.get(str(key or "").lower().replace("-", "").replace(" ", "").replace("_", ""))
    if scale is None:
        raise ValueError(f"unknown scale {key!r}: available {', '.join(SCALES)}")
    return scale


def catalogue() -> list[dict]:
    return [{"scale": s.key, "name": s.name, "measures": s.construct, "items": len(s.items),
             "range": f"0-{s.max_total}", "licence": s.licence} for s in SCALES.values()]


def items(key: str) -> dict:
    """The questionnaire as the patient sees it: instruction, items and options. No scoring, no bands."""
    scale = get(key)
    return {"scale": scale.name, "instruction": scale.instruction,
            "items": [{"number": i + 1, "text": item.text, "options": [label for label, _p in item.options]}
                      for i, item in enumerate(scale.items)]}


def _band(scale: Scale, total: int) -> str:
    for low, high, label in scale.bands:
        if low <= total <= high:
            return label
    return ""


def score(key: str, answers: list) -> dict:
    """Scores one administration. answers: option indices (None / "" / -1 = not answered)."""
    scale = get(key)
    answers = list(answers or [])
    if len(answers) > len(scale.items):
        raise ValueError(f"{scale.name} has {len(scale.items)} items, {len(answers)} answers given")
    answers += [None] * (len(scale.items) - len(answers))
    points: list[int | None] = []
    for number, (item, answer) in enumerate(zip(scale.items, answers), start=1):
        if answer is None or answer == "" or answer == -1:          # -1: not answered (tool calls)
            points.append(None)
            continue
        try:
            index = int(answer)
        except (TypeError, ValueError):
            raise ValueError(f"item {number}: the answer must be an option index 0-{len(item.options) - 1}") from None
        if not 0 <= index < len(item.options) or float(answer) != index:
            raise ValueError(f"item {number}: option index {answer} outside 0-{len(item.options) - 1}")
        points.append(item.options[index][1])
    missing = [i + 1 for i, p in enumerate(points) if p is None]
    risk = [{"item": i + 1, "category": item.risk, "answer": item.options[int(answers[i])][0]}
            for i, item in enumerate(scale.items) if item.risk and points[i]]
    result: dict = {"scale": scale.name, "key": scale.key, "item_points": points, "risk_items": risk,
                    "citation": scale.citation, "licence": scale.licence}
    if missing:
        result.update(total=None, complete=False, missing_items=missing,
                      note="not totalled: unanswered items (no proration)")
        return result
    raw = sum(p for p in points if p is not None)
    total = raw * scale.multiplier
    result.update(total=total, range=f"0-{scale.max_total}", complete=True, band=_band(scale, total))
    if scale.multiplier != 1:
        result["raw_total"] = raw
    if scale.cutoff is not None:
        result["cutoff"] = scale.cutoff
        result["at_or_above_cutoff"] = total >= scale.cutoff
        result["cutoff_meaning"] = scale.cutoff_meaning
    if scale.key == "pcl5":
        clusters = {name: sum(1 for i in rows if points[i] >= 2) for name, (rows, _need) in PCL5_CLUSTERS.items()}
        result["clusters_endorsed"] = clusters
        result["dsm5_cluster_rule_met"] = all(clusters[name] >= need for name, (_r, need) in PCL5_CLUSTERS.items())
    if scale.key == "asrs":
        shaded = sum(1 for p, need in zip(points, ASRS_THRESHOLDS) if p >= need)
        result["shaded_answers"] = shaded
        result["screen_positive"] = shaded >= 4
        result["cutoff_meaning"] = scale.cutoff_meaning
    if scale.key == "who5":
        result["at_or_below_50"] = total <= 50
        result["at_or_below_28"] = total <= 28
    if scale.notes:
        result["notes"] = list(scale.notes)
    return result


CELLS = ("auto", "index", "points")


def _index_of(item: Item, cell, cells_are: str = "auto") -> int | None:
    """A questionnaire cell as an option index: the index itself, the points (when unique) or the label.

    cells_are="index" / "points" says how the export codes the numbers: on an item whose points are not 0..n (AUDIT
    items 9-10: 0, 2, 4) a "2" is otherwise read as points even when the export wrote option indices
    (review 2026-10-29)."""
    if cell is None:
        return None
    text = str(cell).strip()
    if not text:
        return None
    labels = [label.lower() for label, _p in item.options]
    if text.lower() in labels:
        return labels.index(text.lower())
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        raise ValueError(f"answer {text!r} is not an option of {item.text[:40]!r}") from None
    if number != int(number):
        raise ValueError(f"answer {text!r} is not a whole number")
    number = int(number)
    points = [p for _label, p in item.options]
    if cells_are == "index":
        if 0 <= number < len(points):
            return number
        raise ValueError(f"answer {text!r} is outside the option indices 0-{len(points) - 1} for {item.text[:40]!r}")
    if cells_are == "points":
        if points.count(number) == 1:
            return points.index(number)
        raise ValueError(f"answer {text!r} is not one of the points {points} of {item.text[:40]!r}")
    if points == list(range(len(points))):              # options 0..n: index and points coincide
        if 0 <= number < len(points):
            return number
        raise ValueError(f"answer {text!r} is outside 0-{len(points) - 1} for {item.text[:40]!r}")
    if number in points and points.count(number) == 1:
        return points.index(number)
    raise ValueError(f"answer {text!r} does not match the points of {item.text[:40]!r}")


def from_table(key: str, row: dict, columns: list[str], cells_are: str = "auto") -> list[int | None]:
    """One respondent's answers (option indices) from a questionnaire export row, columns in item order."""
    if cells_are not in CELLS:
        raise ValueError(f"cells: one of {', '.join(CELLS)}")
    scale = get(key)
    if len(columns) != len(scale.items):
        raise ValueError(f"{scale.name}: {len(scale.items)} item columns needed, {len(columns)} given")
    missing = [c for c in columns if c not in row]
    if missing:
        raise ValueError(f"columns not in the file: {', '.join(missing)}")
    return [_index_of(item, row.get(column), cells_are) for item, column in zip(scale.items, columns)]
