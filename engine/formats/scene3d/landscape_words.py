"""
The words of landscapes, actions over time and lengths in a request, in the five languages of the composer (Italian,
English, French, Spanish, German), as regular expressions over library.normalise()d text (lower case, no accents,
punctuation as spaces). Read by storyline.py; plain data.

    FEATURE_WORDS   landscape -> the words that name it ("bosco", "lake", "montagnes", "Fluss")
    ACTION_WORDS    action -> the verbs that say it ("corre", "galloping", "broute", "pasta la hierba", "grast")
    ARRIVE_WORDS    reaching a place: the travel before ends there ("arriva a", "reaches", "atteint", "llega")
    TOWARD_WORDS    going towards a place ("verso", "towards", "vers", "hacia")
    THEN_WORDS      what joins two steps ("e poi", "then", "until", "puis", "luego", "dann", "bis")
    SECONDS_WORDS / MINUTES_WORDS   the units of a length ("24 secondi", "half a minute")
    VIDEO_WORDS     what a length is about ("un filmato di 24 secondi", "a 24 second clip")

A word that is also common for something else is left out or kept in a phrase: German "See" (lake) only after an
article ("am See"), Spanish "come" (eats) only with what is eaten, "wood" only as "woods" (a wooden table is no
forest).
"""

from __future__ import annotations

FEATURE_WORDS = {
    "forest": (r"forests?|woods|woodlands?|jungles?|bosc(?:o|hi|hetto|aglia)|forest[ae]|selv[ae]|pinet[ae]|"
               r"forets?|bois|sous bois|bosques?|arboledas?|walde?r?n?|waldes|dschungel"),
    "lake": (r"lakes?|lakeside|lake shore|ponds?|lag(?:o|hi|hetto|hetti)|specchio d acqua|lacs?|etangs?|"
             r"lagos?|lagunas?|(?:am|im|zum|an den|den|der|dem|einem|einen|ein) see|bergsee|waldsee|teich|weiher"),
    "river": (r"rivers?|streams?|creeks?|brooks?|fium[ei]|torrent[ei]|ruscell[oi]|rivieres?|fleuves?|ruisseaux?|"
              r"rios?|arroyos?|fluss|flusse|bach|bache"),
    "mountains": (r"mountains?|mountainous|alps|peaks|montagn[ae]|montuos\w*|mont[ei]|alpi|vette|cime|"
                  r"montagnes?|alpes|sommets|montes|montanas?|cordillera|sierras?|berge?n?|gebirge|alpen|gipfel"),
    "hills": r"hills?|hilly|collin[ae]|collinar\w*|colline|collines|colinas?|lomas?|hugel\w*|hugelig\w*",
}

ACTION_WORDS = {
    "run": (r"runs?|running|gallop\w*|trots?|trotting|races?|racing|sprints?|sprinting|"
            r"corr(?:e|ono|ere|endo)|galopp\w*|trott\w*|"
            r"court|courent|courir|courant|galop\w*|"
            r"corr(?:en|er|iendo)|trot(?:a|an|ar|ando)|"
            r"rennt|rennen|lauft|laufen|galoppiert\w*|trabt|traben"),
    "walk": (r"walks?|walking|strolls?|strolling|wanders?|wandering|ambles?|"
             r"cammin\w*|passeggi\w*|"
             r"marche|marchent|marcher|marchant|se promene\w*|"
             r"camin(?:a|an|ar|ando)|pase(?:a|an|ar|ando)|"
             r"geht|gehen|spaziert\w*|schreitet|wandert"),
    "stop": (r"stops?|stopping|halts?|stands? still|comes? to a (?:stop|halt)|"
             r"si ferm\w*|fermandosi|ferm(?:a|ano|arsi)|"
             r"s arrete\w*|s arreter|"
             r"se det(?:iene|ienen|ener)|se para|se paran|"
             r"halt an|halten an|bleibt stehen|bleiben stehen|steht still"),
    "graze": (r"graz(?:e|es|ing)|eats? (?:the )?grass|eating (?:the )?grass|crops? the grass|"
              r"pascol\w*|bruc\w*|mangi\w*|"
              r"broute\w*|brouter|pait|paissent|paitre|mange\w*|"
              r"past(?:a|an|ar|ando|orea)|come hierba|comer hierba|comiendo hierba|"
              r"grast|grasen|weidet|weiden|frisst|fressen"),
    "drink": (r"drinks?|drinking|bev(?:e|ono|ere|endo)|abbever\w*|"
              r"boit|boivent|boire|buvant|s abreuve\w*|"
              r"beb(?:e|en|er|iendo)|abrev\w*|"
              r"trinkt|trinken|sauft|saufen"),
    "sit": (r"sits?(?: down)?|sitting(?: down)?|sat down|"
            r"si sied\w*|sedut[oaie]|seder\w*|sedersi|accucciat\w*|si accucci\w*|"
            r"s assied\w*|s asseoir|assis(?:e|es)?|"
            r"se sienta\w*|sentad[oa]s?|sentarse|"
            r"sitzt|sitzen|setzt sich|setzen sich|hinsetz\w*"),
    "look": (r"looks? around|looking around|gazes?|"
             r"si guard\w* (?:intorno|attorno|in giro)|guard\w* (?:intorno|attorno)|"
             r"regarde\w* autour|observe\w*|"
             r"mira\w* alrededor|"
             r"schaut sich um|sieht sich um|blickt umher"),
}
ARRIVE_WORDS = (r"arriv\w*|reach(?:es|ing)?|gets? to|comes? to|ends? up at|raggiung\w*|giung\w*|"
                r"atteint|atteignent|atteindre|parvient|"
                r"lleg(?:a|an|ar|ando)|alcanz\w*|"
                r"erreicht\w*|kommt an|ankommt|gelangt")
TOWARD_WORDS = r"towards?|verso|vers|hacia|zum|zur|in richtung"
THEN_WORDS = (r"and then|then|and|after that|afterwards?|until|till|finally|"
              r"e poi|poi|e|ed|quindi|dopodiche|infine|finche|fino a quando|fino a che|"
              r"et puis|puis|et|ensuite|enfin|jusqu a ce qu\w*|"
              r"y luego|luego|y|despues|hasta que|finalmente|"
              r"und dann|dann|und|danach|schliesslich|bis")
SECONDS_WORDS = r"s|sec|secs|seconds?|second[oi]|secondes?|segundos?|sekunden?|sek"
MINUTES_WORDS = r"min|mins|minutes?|minut[oi]|minutos?|minuten?"
HALF_MINUTE = r"half a minute|mezzo minuto|demi minute|une demi minute|medio minuto|eine halbe minute|halbe minute"
VIDEO_WORDS = (r"video|clip|animation|animazione|film|filmato|movie|rendering|render|anima\w*|"
               r"lungo|lunga|long|durata|duration|dure|duree|duracion|dauer|lang|of|di|da|de|von")
