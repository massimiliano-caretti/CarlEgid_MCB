"""
Red-flag triage of symptoms and home readings: ONLY "call 112 / 118 now" or "see a doctor today", never a diagnosis.

  check(text, readings)   the red flags recognised in the user's words (Italian / English patterns) and in readings
                          (blood pressure, glucose, SpO2, temperature, pulse) with fixed thresholds, the level
                          (emergency > today > none) and the FIXED advice of that level

The advice texts are constants, not written by the model, so the emergency answer is the same every time. When no
red flag is recognised the result says so and that this is not a reassurance: the words may not cover the case.
Thresholds (adults): blood pressure 180 / 120 mmHg (hypertensive crisis, American Heart Association); SpO2 92 % or
less at rest = emergency, 93-94 % = today (NHS pulse-oximetry advice); glucose below 54 mg/dL (3.0 mmol/L) = level 2
hypoglycaemia, below 70 mg/dL (3.9 mmol/L) = level 1, 250 mg/dL (13.9 mmol/L) or more = check ketones and call the
doctor (ADA sick-day rules); temperature 40 °C or more, 35 °C or less; resting pulse above 120 or below 40 bpm.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE

EMERGENCY, TODAY, NONE = "emergency", "today", "none"
EMERGENCY_ADVICE = ("CALL 112 NOW (118 where it is still the medical emergency number). Do not drive yourself; stay "
                    "with someone or unlock the door. Do not wait to see whether it passes.")
TODAY_ADVICE = ("SEE A DOCTOR TODAY: your GP, or the out-of-hours doctor (Guardia Medica / continuità assistenziale, "
                "116117 where active). Call 112 if it gets worse or a new sign appears.")
NONE_ADVICE = ("No red flag recognised in these words or readings. This is NOT a reassurance: CarlEgid cannot examine "
               "you. If you are worried, if it lasts or gets worse, call your doctor (or 116117 / 112).")
CRISIS_LINE = ("If you are thinking of ending your life: call 112 now, or Telefono Amico Italia 02 2327 2327; you "
               "can also talk to someone you trust right now.")


@dataclass(frozen=True)
class Flag:
    level: str
    sign: str                       # what was recognised, in plain words (never a disease name)
    pattern: str


FLAGS = (
    Flag(EMERGENCY, "chest pain or pressure",
         r"dolor\w* (?:al|nel|sul|in) petto|dolore toracico|oppressione (?:al|nel|sul) petto|peso sul petto|"
         r"chest (?:pain|tightness|pressure)|pain in (?:my|the|his|her) chest"),
    Flag(EMERGENCY, "serious difficulty breathing",
         r"non riesc\w* a respirare|fatic\w* a respirare|fame d'aria|difficolt\w* (?:a|nel) respirare|"
         r"respiro (?:corto|affannoso) a riposo|labbra (?:blu|viola|cianotiche)|can'?t breathe|cannot breathe|"
         r"struggling to breathe|short(?:ness)? of breath at rest|blue lips|choking"),
    Flag(EMERGENCY, "signs of a possible stroke (face, arm, speech, sudden vision or balance loss)",
         r"bocca storta|viso (?:storto|cadente)|faccia storta|non riesc\w* a parlare|difficolt\w* a parlare|"
         r"parl\w* male all'improvviso|braccio (?:debole|paralizzato|che non si muove)|metà del corpo|"
         r"perdita improvvisa della vista|vedo doppio all'improvviso|face (?:drooping|droops)|facial droop|"
         r"slurred speech|can'?t speak|arm weakness|weakness on one side|one side of (?:my|the|his|her) body|"
         r"sudden (?:numbness|confusion|vision loss|loss of balance)"),
    Flag(EMERGENCY, "sudden, very severe headache",
         r"peggior mal di testa|mal di testa (?:improvviso e )?(?:fortissimo|violentissimo|lancinante)|"
         r"cefalea (?:improvvisa|violenta|a rombo di tuono)|worst headache|thunderclap headache|"
         r"sudden severe headache"),
    Flag(EMERGENCY, "loss of consciousness or a seizure",
         r"svenut\w*|ha perso (?:i sensi|conoscenza)|perdita di coscienza|non risponde (?:agli stimoli|più|quando (?:lo|la) chiamo)|incoscient\w*|"
         r"convulsion\w*|crisi epilettic\w*|fainted|passed out|unconscious|unresponsive|seizure"),
    Flag(EMERGENCY, "heavy bleeding, vomiting or coughing blood",
         r"emorragia|sangue che non si ferma|vomit\w* (?:con )?(?:il )?sangue|toss\w* sangue|sput\w* sangue|"
         r"bleeding (?:that )?(?:won'?t|will not|does not|doesn'?t) stop|heavy bleeding|vomiting blood|"
         r"coughing (?:up )?blood"),
    Flag(EMERGENCY, "a severe allergic reaction (swelling of throat, tongue or lips)",
         r"gola (?:gonfia|chiusa)|lingua gonfia|labbra gonfie|shock anafilattico|anafilassi|"
         r"throat (?:swelling|closing)|swollen (?:tongue|lips|throat)|anaphyla\w*"),
    Flag(EMERGENCY, "thoughts of suicide or self-harm",
         r"voglio (?:morire|uccidermi|farla finita)|pensieri suicid\w*|togliermi la vita|suicid\w*|"
         r"kill myself|end my life|want to die|self[- ]harm|farmi del male"),
    Flag(EMERGENCY, "poisoning or an overdose",
         r"overdose|avvelenat\w*|intossicat\w*|ho ingerito|ha ingerito|(?:ho|ha) preso troppe "
         r"(?:pastiglie|compresse|pillole)|swallowed (?:bleach|poison|pills)|took too many (?:pills|tablets)|"
         r"poisoned"),
    Flag(EMERGENCY, "fever with a stiff neck or a rash that does not fade under pressure",
         r"(?:febbre|fever).{0,50}(?:collo rigido|rigidit\w* (?:del collo|nucale)|stiff neck|macchie che non "
         r"scompaiono|rash that does(?:n'?t| not) fade)|(?:collo rigido|stiff neck).{0,50}(?:febbre|fever)"),
    Flag(EMERGENCY, "sudden severe abdominal pain or a rigid abdomen",
         r"dolore (?:addominale|alla pancia) (?:fortissimo|improvviso|lancinante)|addome (?:duro|rigido)|"
         r"pancia dura come una tavola|severe (?:abdominal|stomach) pain|rigid abdomen"),
    Flag(EMERGENCY, "a serious injury or a hard blow to the head",
         r"incidente grave|trauma cranico|(?:ha|ho) battuto (?:forte )?la testa|head injury|"
         r"hit (?:my|his|her) head hard"),
    Flag(TODAY, "fever in a baby (under 3 months: a doctor NOW, at the emergency room)",
         r"(?:neonat\w*|lattante|bimb\w* di (?:[1-3]|un|due|tre) mes\w*|newborn|infant|baby).{0,60}"
         r"(?:febbre|fever)|(?:febbre|fever).{0,60}(?:neonat\w*|lattante|newborn|infant)"),
    Flag(TODAY, "fever lasting 3 days or more, or 40 °C",
         r"febbre (?:da|per|che dura da) (?:[3-9]|tre|quattro|cinque|sei|sette) giorni|"
         r"fever for (?:[3-9]|three|four|five|six|seven) days|febbre (?:a|sopra i?|oltre i?) ?(?:40|41)|"
         r"fever (?:of|over|above) (?:40|104)"),
    Flag(TODAY, "blood in the urine or in the stools, or black stools",
         r"sangue nelle (?:urine|feci)|urine (?:rosse|con sangue)|feci (?:nere|catramose|con sangue)|"
         r"blood in (?:my |the )?(?:urine|stool|stools)|black (?:tarry )?stools?"),
    Flag(TODAY, "a swollen, painful calf or leg",
         r"polpaccio (?:gonfio|caldo e gonfio)|gamba gonfia e (?:dolente|calda|rossa)|"
         r"swollen (?:and painful )?(?:calf|leg)|calf (?:is )?swollen"),
    Flag(TODAY, "no urine for many hours (dehydration)",
         r"non (?:urino|faccio pipì|fa pipì) da|no urine for|haven'?t (?:urinated|peed) (?:in|for)"),
    Flag(TODAY, "a painful red eye or a sudden change in vision",
         r"occhio rosso e dolente|dolore all'occhio|painful red eye|eye pain with"),
    Flag(TODAY, "burning urination with fever or back / flank pain",
         r"bruciore.{0,40}febbre|(?:febbre|fever).{0,40}(?:fianco|flank)|burning.{0,40}fever"),
)
_COMPILED = tuple((flag, re.compile(flag.pattern, re.IGNORECASE)) for flag in FLAGS)
NEUROLOGICAL = ("chest pain or pressure", "serious difficulty breathing",
                "signs of a possible stroke (face, arm, speech, sudden vision or balance loss)")


def _number(value) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def reading_flags(readings: dict, symptoms: bool = False) -> list[tuple[str, str]]:
    """(level, sign) of home readings: systolic, diastolic (mmHg), glucose (mg/dL; glucose_mmol in mmol/L), spo2 (%),
    temperature (°C), pulse (bpm at rest). `symptoms`: chest pain / breathing / stroke signs were also described."""
    found = []
    systolic, diastolic = _number(readings.get("systolic")), _number(readings.get("diastolic"))
    if (systolic is not None and systolic >= 180) or (diastolic is not None and diastolic >= 120):
        shown = f"{systolic:g}/{diastolic:g}" if systolic is not None and diastolic is not None else \
            f"{systolic if systolic is not None else diastolic:g}"
        if symptoms:
            found.append((EMERGENCY, f"blood pressure {shown} mmHg together with the symptoms described"))
        else:
            found.append((TODAY, f"blood pressure {shown} mmHg (180/120 or more): rest 5 minutes and measure again; "
                                 "if it stays that high, call the doctor today, or 112 if any symptom appears "
                                 "(chest pain, breathlessness, weakness, speech or vision problems)"))
    glucose = _number(readings.get("glucose"))
    if glucose is None and _number(readings.get("glucose_mmol")) is not None:
        glucose = _number(readings.get("glucose_mmol")) * 18.0156
    if glucose is not None:
        if glucose < 54:
            found.append((EMERGENCY, f"glucose {glucose:.0f} mg/dL (below 54): take 15-20 g of fast sugar now if "
                                     "able to swallow; call 112 if confused, drowsy or unable to swallow"))
        elif glucose < 70:
            found.append((TODAY, f"glucose {glucose:.0f} mg/dL (below 70): take 15 g of fast sugar now and measure "
                                 "again in 15 minutes"))
        elif glucose >= 250:
            found.append((TODAY, f"glucose {glucose:.0f} mg/dL (250 or more): check ketones if you can and call "
                                 "your doctor today; 112 if vomiting, breathing fast or drowsy"))
    spo2 = _number(readings.get("spo2"))
    if spo2 is not None:
        if spo2 <= 92:
            found.append((EMERGENCY, f"oxygen saturation {spo2:g} % at rest (92 or less)"))
        elif spo2 <= 94:
            found.append((TODAY, f"oxygen saturation {spo2:g} % at rest (93-94)"))
    temperature = _number(readings.get("temperature"))
    if temperature is not None and (temperature >= 40 or temperature <= 35):
        found.append((TODAY, f"body temperature {temperature:g} °C"))
    pulse = _number(readings.get("pulse"))
    if pulse is not None and (pulse > 120 or pulse < 40):
        level = EMERGENCY if symptoms else TODAY
        found.append((level, f"resting pulse {pulse:g} bpm"))
    return found


def check(text: str = "", readings: dict | None = None) -> dict:
    """The red flags of a description and of readings, the level and the fixed advice."""
    words = re.sub(r"\s+", " ", str(text or "")).strip()
    signs: list[tuple[str, str]] = []
    for flag, pattern in _COMPILED:
        if pattern.search(words):
            signs.append((flag.level, flag.sign))
    symptoms = any(sign in NEUROLOGICAL for _, sign in signs)
    signs += reading_flags(readings or {}, symptoms)
    level = EMERGENCY if any(l == EMERGENCY for l, _ in signs) else TODAY if signs else NONE
    result = {"level": level,
              "advice": {EMERGENCY: EMERGENCY_ADVICE, TODAY: TODAY_ADVICE, NONE: NONE_ADVICE}[level],
              "red_flags": [{"level": l, "sign": s} for l, s in signs],
              "notice": NOT_A_MEDICAL_DEVICE + " This is a red-flag check, not a diagnosis."}
    if any(s == "thoughts of suicide or self-harm" for _, s in signs):
        result["crisis"] = CRISIS_LINE
    return result


def answer_text(result: dict) -> str:
    """The result as the text the model must put FIRST in its answer (advice before anything else)."""
    lines = [result["advice"]]
    if result.get("crisis"):
        lines.append(result["crisis"])
    for item in result["red_flags"]:
        lines.append(f"- {item['level'].upper()}: {item['sign']}")
    lines.append(result["notice"])
    return "\n".join(lines)
