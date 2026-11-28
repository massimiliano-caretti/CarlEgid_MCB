"""
The cue lists of an irony read from its context (TODO_LIST R29.1-R29.4; the rules are irony_context.py, settings
personality.irony_context and its three rules, OFF by default). Presence owns the reading of the user's words: one
marked English list per cue, each catalog (interface/i18n/<code>.json) adds that language's own phrases
(presence/cue_words.py syntax). Pure: no I/O beyond the catalogs, nothing of the text kept.

  POSITIVE        a positive evaluation ("great", "che bello", "génial"): sarcasm's positive side (Riloff et al. 2013)
                  and the pragmatic insincerity of an irony on a failed expectation (Utsumi 2000)
  NEGATIVE        a negative situation of everyday life ("late again", "di nuovo in ritardo", "en panne"): sarcasm's
                  negative side (Riloff's situation phrases); person_reading's bad outcomes count as well
  FORECAST        an expectation told: a forecast or a plan ("it'll be easy", "sarà una passeggiata", "doveva essere
                  facile"); emotion_causes.WISH (a hope) counts as well (Utsumi's expectation)
  ECHO            a remark attributed to someone earlier ("you said", "dicevi", "so much for"): the echoic mention
                  (Sperber & Wilson 1981; Wilson & Sperber 1992); never "as you said" (an echo that endorses)
  DEPENDS         a go-ahead whose meaning flips with the irony ("go ahead", "procedi", "va bene così"): the answer
                  depends on the reading, so a middling one is asked about (R29.4)

WHAT IS OURS: the lists are a lower bound (a missed phrase only means the rule does not fire), checked against
everyday sentences that are NOT the cue, per language, and against real sincere lines of the persons' talks
(tests/unit/domains/everyday/presence/test_irony_context.py).
"""

from __future__ import annotations

from engine.core.i18n import mark

POSITIVE = mark("great|so great|just great|wonderful|perfect|just perfect|fantastic|awesome|brilliant|lovely|"
                "excellent|amazing|terrific|marvellous|marvelous|how nice|how lovely|how wonderful|i love it|"
                "i just love|so much fun|what fun|what a joy|best day ever|my lucky day|thanks a lot|nice one")
NEGATIVE = mark("late again|running late|delayed|is late|was late|cancelled|canceled|broke down|broken down|it broke|"
                "is broken|broke again|stopped working|doesn't work|does not work|won't start|crashed|"
                "stuck in traffic|traffic jam|in a queue|waited for hours|waiting for hours|it's raining|"
                "it is raining|pouring rain|flat tyre|flat tire|out of order|lost my keys|missed the train|"
                "missed the bus|missed my flight|power cut|no internet|internet is down|overtime|working late|"
                "another bug|more bugs|failed again|my phone died|battery died|ignored me|stood me up|on strike")
FORECAST = mark("it'll be easy|it will be easy|it'll be quick|it will be quick|it'll be fine|it will be fine|"
                "it'll be fun|it will be fun|piece of cake|a walk in the park|should be easy|should be quick|"
                "should be fine|nothing can go wrong|what could go wrong|it can't go wrong|i'm sure it'll|"
                "i'm sure it will|this time it'll|this time it will|was supposed to be|was meant to be|"
                "it's going to be great|it's going to be easy|i'll finally")
ECHO = mark("you said|you told me|you were saying|didn't you say|weren't you saying|"
            "he said|she said|they said|they told me|so much for|famous last words|your words")
DEPENDS = mark("go ahead|do it|proceed|send it|yes please|keep it|leave it like that|leave it as it is|that's fine|"
               "it's fine like this|sounds good|i'll take it|book it|buy it|delete it|use it|ship it")

LISTS = {"positive": POSITIVE, "negative": NEGATIVE, "forecast": FORECAST, "echo": ECHO, "depends": DEPENDS}

__all__ = ["POSITIVE", "NEGATIVE", "FORECAST", "ECHO", "DEPENDS", "LISTS"]
