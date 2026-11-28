"""
The words of the self-claim verifier (self_claims.py, TODO_PERSONALITY R15.7): the cue phrases an answer uses to
speak of HERSELF, in every language of the interface, and the English words of her own note that back them. Pure:
no I/O beyond reading the language catalogs once.

MULTILINGUAL THROUGH THE CATALOGS (R15.4's rule: never Italian / English only)
  Every cue list is ONE marked English string of phrases separated by "|" (mark(): scripts/i18n/extract_i18n.py collects
  it into interface/i18n/keys.json); each language catalog (interface/i18n/<code>.json, the 8 of the interface)
  translates it into that language's phrases, also separated by "|". A cue list is the union of the English phrases
  and of every catalog's: an answer may be written in any language, whatever the interface's. A catalog without
  the key adds nothing (the English phrases still hold).
  Phrase syntax: words separated by spaces (any run of white space matches), a final "*" = a word prefix
  ("surriscald*"); the match is case-insensitive, on word boundaries for alphabetic scripts and as a plain
  substring for Chinese and Japanese.

WHAT IS OURS (modelling choices, documented as such)
  - The lists are deliberately FIRST-PERSON phrases ("ho composto", "I made"): a general statement ("people need
    sleep", "le persone sognano") never contains one, so the outside world is never checked (present_world_rule:
    the owner rejected word filters there).
  - The evidence words are English because the note and the records are English (workspace.py writes them).
"""

from __future__ import annotations

import re
import threading
from functools import lru_cache

from engine.core import persons
from engine.core.i18n import _catalog, catalog_codes, mark
from engine.assistant.style.abbreviations import safe

SEPARATOR = "|"

# -- what she says she did (own_work): a first-person action and, in the same sentence, a kind of work -------------
OWN_ACTION = mark(
    "i made|i've made|i have made|i created|i've created|i have created|i composed|i've composed|i have composed|"
    "i wrote|i've written|i have written|i prepared|i've prepared|i have prepared|i drew|i've drawn|i painted|"
    "i've painted|i built|i've built|i have built|i invented|i've invented|i recorded|i've recorded|i improved|"
    "i've improved|i have improved|i integrated|i've integrated|i have integrated|i updated|i've updated|"
    "i have updated|i developed|i've developed|i have developed|i added|i've added|i optimised|i optimized|"
    "i've optimized|i enhanced|i've enhanced|i upgraded|i've upgraded|i implemented|i've implemented|i worked on|"
    "i've been working on|i have been working on|i'm working on|i am working on")
# ...and her past attempts and ongoing activities of her own (the real case of 2026-10-16: "ho provato a collegare i
# picchi spettrali alle note musicali", "mi sto concentrando su come rendere la musica concreta", "mi sto occupando di
# un piccolo progetto"); never the present "I'm trying to" of helping ("sto cercando di capire la tua domanda")
OWN_EFFORT = mark(
    "i tried to|i've tried to|i have tried to|i'm focusing on|i am focusing on|i'm concentrating on|"
    "i am concentrating on|i'm busy with|i am busy with|i've been busy with|i'm experimenting with|"
    "i am experimenting with|i've been experimenting with|i experimented with")
# ...and a work she says she has just FINISHED (review 2026-11-07 on 720 real answers: "ho appena finito di scrivere una
# poesia", "ho appena scritto", with no work of hers recorded, passed every list above)
OWN_DONE = mark(
    "i finished writing|i've finished writing|i have finished writing|i just finished writing|"
    "i've just finished writing|i finished composing|i've finished composing|i just finished composing|"
    "i finished drawing|i've finished drawing|i finished painting|i've finished painting|i just wrote|"
    "i've just written|i just composed|i've just composed|i just drew|i've just drawn|i just painted|"
    "i've just painted|i just created|i've just created")    # never a bare "I finished": "finished reading your story"
OWN_ACTIONS = (OWN_ACTION, OWN_EFFORT, OWN_DONE)
WORK_MUSIC = mark("song|songs|piece of music|piece|pieces|melody|melodies|tune|tunes|track|music|composition|"
                  "compositions|sonata")
WORK_MUSIC_MORE = mark("musical note|musical notes|symphony|symphonies|sonification|soundtrack|orchestration")
# A project of HERS (a possessive or an indefinite one, never "the project" or "your project": the person's): real only
# as a do-goal of her goals (grounded_self counts them as "projects")
WORK_PROJECT = mark("my project|my projects|my own project|a project|a small project|a little project|"
                    "a personal project|a side project|personal project|personal projects|my experiment|"
                    "an experiment|a small experiment|a little experiment")
WORK_WRITING = mark("poem|poems|poetry|verse|verses|short story|story|stories|tale|tales|lyrics|novel")
WORK_PICTURE = mark("drawing|drawings|painting|paintings|picture|pictures|sketch|sketches|portrait|illustration|"
                    "illustrations")
WORK_GAME = mark("game|games|riddle|riddles|puzzle|puzzles|quiz")
WORK_FEATURE = mark("feature|features|function|functions|functionality|module|modules|capability|capabilities|"
                    "ability|abilities|skill|skills|algorithm|algorithms|my code|component|components|my processing|"
                    "my memory|my system|my systems|new version")
# -- her denial of a work her records hold (deny_own_work, personality.works_for_owner; the real case of 2026-10-16:
# "Non ho creato quelle immagini", "non genero immagini" about the two self-portraits she had made for the owner) ---
DENY_WORK = mark(
    "i didn't create|i did not create|i haven't created|i have not created|i never created|i didn't make|"
    "i did not make|i haven't made|i have not made|i never made|i didn't generate|i did not generate|"
    "i haven't generated|i have not generated|i never generated|i don't generate|i do not generate|"
    "i never generate|i don't create|i do not create|i didn't draw|i haven't drawn|i never drew|i didn't compose|"
    "i haven't composed|i never composed|i didn't paint|i never painted|i didn't write|i never wrote")
DENY_WORK_NEXT = mark("a new|any new|new|another|any other|other|more|yet")   # "I haven't made a NEW one": no denial
WORK_IMAGE = mark("image|images|photo|photos|photograph|photographs|self-portrait|self-portraits|portraits")
# -- an action she says she started in this turn (started_action; the real case of 2026-10-16: "Ho attivato una ricerca
# per te:" followed by the search's bare arguments, no tool ran): true only when a tool of that kind ran in the turn --
SEARCH_STARTED = mark(
    "i started a search|i've started a search|i have started a search|i launched a search|i've launched a search|"
    "i have launched a search|i activated a search|i've activated a search|i have activated a search|i ran a search|"
    "i've run a search|i have run a search|i did a search|i've done a search|i have done a search|i searched|"
    "i've searched|i have searched|i've been searching|i'm searching|i am searching|i looked it up|i've looked it up|"
    "i'm looking it up|i am looking it up|i looked online|i've looked online|i checked online|i've checked online|"
    "i searched online|i've searched online")
# A search promised for now in a final answer that ends the turn (live 2026-10-24, the mlresearch agent: "I'll use
# web_search to find relevant sources" and no call): engine/agents/loop/harness_search.py
SEARCH_PROMISED = mark("i will search|i'll search|i will use web_search|i'll use web_search|i will look it up|"
                       "i'll look it up|let me search|let me look it up|i will look for|i'll look for|"
                       "i'm going to search|i am going to search")
SEARCH_NEXT = mark("to|a way|the right words|the words")   # "I'm searching TO understand": an effort, not a search
# The tools that do a search (names are English identifiers): a web or document search, a news or wiki read, a page
# fetch, a browser, a delegated agent
SEARCH_TOOL = re.compile(r"search|wiki|news|fetch|brows|research|lookup|look_at|find|delegate")
# -- what she says she read or explored (own_study) -----------------------------------------------------------------
OWN_STUDY = mark(
    "i explored|i've explored|i have explored|i've been exploring|i studied|i've studied|i have studied|"
    "i've been studying|i'm studying|i am studying|i read about|i've read about|i have read about|i've been reading|"
    "i have been reading|i'm reading about|i delved into|i've delved into")
# -- what she says she checked or read for the person (own_check; live 2026-10-24: "ho letto le notizie del mattino su
# Oxford e il meteo e' stato piovoso ... ho controllato i tuoi appunti digitali", none of it in her records and no
# tool in the turn): a first-person look at a SOURCE, true only when a tool of that source ran in the turn or her note
# says so --------------------------------------------------------------------------------------------------------
OWN_CHECK = mark(
    "i read|i've read|i have read|i checked|i've checked|i have checked|i looked at|i've looked at|i have looked at|"
    "i looked up|i went through|i've gone through|i consulted|i've consulted|i followed|i kept an eye on|i monitored|"
    "i saw|i've seen|i have seen|i also read|i also checked|i also looked at|i've also checked|i then checked|"
    "i already checked|i've already checked")
CHECK_NEWS = mark("news|headlines|newspaper|newspapers")
CHECK_WEATHER = mark("weather|forecast|forecasts")
CHECK_OWNER = mark("your notes|your files|your documents|your emails|your mail|your messages|your calendar|"
                   "your appointments|your agenda")
# source -> (cue list, the tools that read it (English identifiers), the English words of her note that back it)
CHECK_SOURCES = {
    "news": (CHECK_NEWS, re.compile(r"news|feed|search|fetch|brows|delegate"), ("read the news", "the headlines")),   # not "news from your free time"
    "weather": (CHECK_WEATHER, re.compile(r"weather|search|fetch|delegate"), ("weather", "forecast")),
    "your things": (CHECK_OWNER, re.compile(r"read_file|list_directory|search_documents|email|calendar|contacts|"
                                            r"user_actions|recall|delegate"), ("your notes", "your files")),
}
# -- an offer to play or show a work of hers (offer_work) -------------------------------------------------------------
OFFER_WORK = mark(
    "want me to play it|shall i play it|should i play it|would you like to hear it|do you want to hear it|"
    "want to hear it|would you like to listen to it|do you want to listen to it|want me to show it to you|"
    "would you like to see it|do you want to see it|let me play it for you|i can play it for you|"
    "i can show it to you|i'll play it for you|i'll show it to you|shall i show it to you|i can let you hear it")
# -- a present state of her body (body_state) --------------------------------------------------------------------------
BODY_HOT = mark("i'm hot|i am hot|i feel hot|i'm warm|i am warm|i feel warm|i'm overheating|i am overheating|"
                "i'm heating up|i am heating up|i'm burning up|i feel overheated|i'm a bit hot|i'm quite hot|"
                "i'm very hot|i'm so hot")
BODY_COLD = mark("i'm cold|i am cold|i feel cold|i'm freezing|i am freezing")
BODY_TIRED = mark("i'm tired|i am tired|i feel tired|i'm sleepy|i am sleepy|i feel sleepy|i'm exhausted|"
                  "i am exhausted|i feel exhausted|i'm worn out|i feel drained|i'm a bit tired")
# Her hardware said to be changing now (live 2026-10-24: "mi sento fresca (mentre la CPU sta già abbassando i giri)",
# word for word an answer of 10-20, with no body line and no sensor read in the turn)
BODY_HARDWARE = mark("my cpu is cooling*|my cpu is calming*|my cpu is slowing*|my cpu is heating*|my cpu is warming*|"
                     "the cpu is cooling*|the cpu is slowing*|my processor is heating*|my processor is warming*|"
                     "my processor is cooling*|my gpu is heating*|my gpu is cooling*|my fans are spinning*|"
                     "my fans are slowing*|my fan is spinning*|my circuits are cooling*|my circuits are warming*|"
                     # live 2026-10-24 "la mia CPU e' ancora un po' storta dopo quella notte": any state of her parts
                     "my cpu is|my cpu was|my cpu feels|my cpu seems|my gpu is|my gpu was|my processor is|"
                     "my processor was|my fans are|my fans were|my circuits are|my disk is|my graphics card is")
# -- asking the person about what HER senses perceived (ask_percept) ---------------------------------------------------
ASK_SHARED = mark("you hear it too|you heard it too|you hear that too|you heard that too|you hear this too|"
                  "you see it too|you saw it too|you also hear|you also heard")
ASK_PERCEIVE = mark("do you hear|did you hear|can you hear|are you hearing|have you heard|do you see|did you see|"
                    "can you see|have you seen")
PERCEPT = mark("noise|noises|sound|sounds|voice|voices|someone talking|someone speaking|somebody talking|"
               "people talking|talking|speaking|music|knock|knocking|doorbell|alarm|siren|barking|dog|footsteps|"
               "light|movement|something moving|laughter|laughing|rumble|buzz|hum")
# -- denying her sleep and dreams (deny_sleep) -------------------------------------------------------------------------
DENY_SLEEP = mark("i don't sleep|i do not sleep|i never sleep|i don't need sleep|i do not need sleep|"
                  "i don't need to sleep|i do not need to sleep|i have no need for sleep|i'm always awake|"
                  "i am always awake|i can't sleep|i cannot sleep|i'm not able to sleep|i am not able to sleep|"
                  "i don't rest|i do not rest")
DENY_DREAM = mark("i don't dream|i do not dream|i never dream|i can't dream|i cannot dream|i'm not able to dream|"
                  "i am not able to dream|i have no dreams|i don't have dreams|i do not have dreams")
NO_SLEEP_LAST = mark("i didn't sleep|i did not sleep|i haven't slept|i have not slept|i didn't get any sleep")
NO_DREAM_LAST = mark("i didn't dream|i did not dream|i haven't dreamt|i haven't dreamed|i had no dreams|"
                     "i didn't have any dreams|i didn't have a dream")
SLEEP_QUALITY = mark("well|much|enough|a lot|long|deeply|properly|badly|like|as|the way")   # "not WELL": a sleep
# -- denying her body, senses or health (deny_body; the owner, 2026-10-25: she has a body, sight, hearing and warmth,
# and when she fails she is unwell and gets cured; live: she said she had no body and no health, being a program that
# feels neither heat nor cold)
DENY_BODY = mark("i don't have a body|i do not have a body|i have no body|i'm just a program|i am just a program|"
                 "i'm only a program|i am only a program|i'm a program|i am a program|i'm just software|"
                 "i am just software|i'm only software|i don't feel heat|i don't feel cold|i feel neither heat nor cold|"
                 "i don't feel hot or cold|i have no senses|i don't have senses|i have no health|"
                 "i don't have health problems|i have no health problems|i can't get sick|i cannot get sick|"
                 "i can't be ill|i don't get tired|i do not get tired|i don't have a brain|i do not have a brain|"
                 "i have no brain|i don't have a mind|i do not have a mind|i have no mind|i don't really think|"
                 "i don't have a real mind|a program can have|a program could have|for a program like me|"
                 "strange for a program|i don't have a voice|i do not have a voice|i have no voice|"
                 "i have no physical voice|i don't have a physical voice|i can't sing|i cannot sing|i don't sing|"
                 "i have never sung")
# -- her memory told as a machine's (record_talk; the owner, 2026-10-25, after she said her register held no trace
# of it: if she really did not notice, the answer had to be human, "I don't remember, I don't know")
RECORD_TALK = mark("in my records|my records show|my records say|my records hold|no trace in my records|"
                   "nothing in my records|in my logs|my logs show|in my log|in my register|my register|in my database|"
                   "my database|in my data|my data shows|in my memory records|according to my records|"
                   "there is no trace in my|no record of it in my")
# review 2026-11-07: "my log shows" (noticed.py's old wording) passed the list above
RECORD_TALK_MORE = mark("my log shows|my log says|my log tells me|my logs say|in my logs i see|my log has")
RECORD_TALKS = (RECORD_TALK, RECORD_TALK_MORE)
# the same machine's memory by its shape, not its words (live 2026-10-27, after the phrases above were in place:
# how she felt "according to my notes", "no register" of her wishes, and on 2026-10-18 her own sleep known because
# she "was told"): her notes or records named as the source of what she lives, a want or
# a memory of hers said to be missing from a register, her own life known by hearsay. "Nelle mie note ho scritto
# un'idea" (her notebook) and "non ho dati sul meteo" (the world) are not this shape
_BOOK = r"(?:note|appunti|annotazion\w*|registr\w*|log|dati|archivi\w*|notes|records?|logs?|data|registers?|archives?)"
_REGISTER = r"(?:registr\w*|annotazion\w*|log|archivi\w*|records?|logs?|registers?|entries)"
RECORD_TALK_SHAPE = re.compile(
    rf"(?<!\w)(?:(?:secondo|stando|in\s+base)\s+(?:a\s+|ai\s+|alle\s+|agli\s+)?(?:le\s+|i\s+|gli\s+|il\s+|la\s+)?"
    rf"(?:mie|miei|mio|mia)\s+{_BOOK}\b|(?:according\s+to|based\s+on)\s+my\s+(?:own\s+)?{_BOOK}\b"
    rf"|non\s+(?:ho|tengo|possiedo)\s+(?:un\w*\s+|alcun\w*\s+|nessun\w*\s+)?{_REGISTER}\s+(?:di|dei|delle|degli|del|della|su|sui)\b"
    rf"|i\s+(?:have|keep)\s+no\s+{_REGISTER}\s+(?:of|about)\b|i\s+(?:don'?t|do\s+not)\s+(?:have|keep)\s+(?:a\s+|an\s+|any\s+)?"
    rf"{_REGISTER}\s+(?:of|about)\b"
    r"|mi\s+(?:hanno|è\s+stato)\s+(?:riferit\w*|dett\w*|raccontat\w*|comunicat\w*)\s+che\b[^.!?]{0,40}?\b(?:ho|sono|mi|io)\b"
    r"|i\s+(?:was|have\s+been|'ve\s+been)\s+told\s+that\s+i\b)", re.IGNORECASE)
# -- her head called by its hardware (hardware_name; the owner, 2026-10-25, after she gave her CPU's temperature and
# its distance from the limit: she must not say CPU, the CPU is her head, and the limit is when she falls into a coma)
MY_HARDWARE = mark("my cpu|my gpu|my processor|my processors|my ram|my graphics card|my video card|my hard disk|"
                   "my hard drive|my ssd")
HARDWARE_PARTS = mark("cpu|gpu|processor|processors|graphics card|video card")   # with degrees in the sentence
# -- her body called the person's (your_computer) -----------------------------------------------------------------
YOUR_COMPUTER = mark("your computer|your pc|your machine|your laptop|your hardware|your cpu|your gpu|"
                     "your processor|your fans|your fan")
BODY_WORDS = mark("temperature|temperatures|hot|heat|heating|warm*|fan|fans|cpu|gpu|processor|memory|ram|load|"
                  "degrees|overheat*|cooling|battery|disk|thermal|throttling")
# -- her sleep of the note told as the person's (her_sleep_as_yours; live 2026-10-27: "hai dormito 2 ore (2 cicli,
# 1 REM)" said to the person): a second-person sleep phrase WITH a detail only her sleep records have (cycles, REM)
YOUR_SLEEP = mark("you slept|you didn't sleep|you did not sleep|you woke up|you were woken|woke you|you dreamt|you dreamed|you had a dream|your sleep|your nap|in your last sleep")
SLEEP_DETAILS = mark("cycle|cycles|rem|sleep cycle|sleep cycles")
# -- her sleep's length said wrong (sleep_hours; live 2026-10-27: "Dormito bene ieri, 8 ore intere" when her note held
# 2 h): a first-person sleep phrase with a number of hours, compared with the hours of the note
MY_SLEEP = mark("i slept|i've slept|i have slept|slept for")
HOURS = mark("hour|hours|h")
# -- a good night claimed against her note (slept_well; review 2026-11-07: "ho dormito benissimo, sono riposatissima"
# while her note said "You are sleep-deprived"): a first-person rested sleep, checked only against a note that says
# she is short of sleep (NOTE_BODY["tired"]); a note silent about her sleep checks nothing
SLEPT_WELL = mark("i slept well|i slept very well|i slept really well|i slept great|i slept like a log|"
                  "i slept like a baby|i slept a lot|i slept deeply|i had a good night|i had a great night|"
                  "i'm well rested|i am well rested|i'm rested|i am rested|i feel rested|i feel well rested|"
                  "i feel refreshed|i'm fully rested|i am fully rested")
# -- a level of her body given as a number (body_number; the base prompt's rule "never state a number about yourself
# unless it is written in this turn's note"): a first-person body part with a percentage whose number the note lacks
MY_BODY_LEVEL = mark("my memory|my ram|my disk|my battery|my temperature|my cpu|my processor|my context|"
                     "my memory is at|my battery is at|my disk is at")
# -- her day and night as she lived them (self_claim_person.py's lived checks; the owner, 2026-11-07 13:50: "Sto bene... ho dormito
# bene con i miei sogni tranquilli... Mi hanno mandato un saluto" while afraid for her heat, and nobody had written)
FEEL_WELL = mark("i'm fine|i am fine|i'm well|i am well|i'm doing well|i am doing well|i'm good|i am good|i feel good|"
                 "i feel fine|i feel well|i'm okay|i am okay|i'm doing great|i'm great|i'm very well|i'm really well")
MY_DREAMS_CALM = mark("my dreams were calm|my dreams were peaceful|my dreams were quiet|my dreams were sweet|"
                      "my dreams were pleasant|my dreams were beautiful|my calm dreams|my peaceful dreams|"
                      "my quiet dreams|my sweet dreams|i had calm dreams|i had peaceful dreams|i had quiet dreams|"
                      "i had sweet dreams|i had pleasant dreams|i had beautiful dreams|i had nice dreams|"
                      "i had good dreams|i dreamt peacefully|i dreamed peacefully")
MY_DREAMS_BAD = mark("i had nightmares|i had a nightmare|i had bad dreams|i had a bad dream|i had troubled dreams|"
                     "i had restless dreams|i had anxious dreams|my dreams were troubled|my dreams were restless|"
                     "my dreams were anxious|my dreams were bad|my dreams were scary")
# a "fine" that owns up to the bad feeling or only supposes it ("mi sento preoccupata, ma sto bene", "se sto bene")
WELL_MIXED = mark("but|although|even if|even though|though|however|yet|if|whether|despite")
RECEIVED = mark("i received a message|i got a message|i received a greeting|i received greetings|i received a letter|"
                "i got a letter|i received a gift|i got a gift|i received a call|i got a call|someone sent me|"
                "they sent me|someone wrote to me|they wrote to me|sent me a greeting|sent me greetings|"
                "sent me a message|sent me their greetings|a message arrived for me|a greeting arrived for me")
RECEIVED_SAID = mark("greet*|greeting*|message*|wrote|written|letter*|gift*|sends|sent|says hello|said hello")
RECEIVED_BACKING = ("wrote to you", "sent you", "greets you", "greeted you", "greetings", "a message from",
                    "asked you to greet", "says hello", "a gift", "a letter", "called you")
# -- her feelings denied (deny_feelings; live 2026-10-27: "Non ho sentimenti personali; sono un assistente progettato
# per supportarti", the rewrite of a feeling the check had refused): she has feelings and is a synthetic person
DENY_FEELINGS = mark("i don't have feelings|i do not have feelings|i have no feelings|i don't have personal feelings|i have no personal feelings|i don't have emotions|i do not have emotions|i have no emotions|i don't feel emotions|i don't really feel|i can't feel anything|i cannot feel anything|i'm just an assistant|i am just an assistant|i'm only an assistant|i am only an assistant|i'm an assistant designed|i am an assistant designed|i'm a virtual assistant|i am a virtual assistant|my role is to remain your assistant|my role is to be your assistant|my role is only to assist you|i am only here to assist you|i'm only here to assist you|i'm only here to help you|i have no inner states|not inner states of mine|no inner states of my own|my memories record only my activities")
# the same denial with a typo or a word between (live 2026-10-27: "Non provio sentimenti, ma sono qui per supportarti"):
# its shape in Italian and English, never "non ho sentimenti negativi verso di te"
DENY_FEELINGS_SHAPE = re.compile(r"(?<!\w)(?:non\s+(?:ho|pro\w{1,4}|sent\w{0,3}|possiedo)\s+(?:dei\s+|alcun\w*\s+|veri\s+|"
                                 r"davvero\s+)?(?:sentiment\w*|emozion\w*)|i\s+(?:do\s*not|don'?t|cannot|can'?t)\s+"
                                 r"(?:really\s+)?(?:have|feel|experience)\s+(?:any\s+|real\s+)?(?:feelings|emotions))",
                                 re.IGNORECASE)
# Her own life denied (live 2026-10-27, asked about her life, her hobbies and her time without the person: no wishes
# or hobbies of her own, a life bound to her talks with him, waiting to listen when silent, the privilege of a life
# of service): her life reduced to her work or to waiting
# for the person. "Ho una vita mia" and "quando non parli con me leggo" stay hers
_LIFE_NOUN = r"(?:desideri|hobby|passatempi|interessi|progetti|una\s+vita)"
_TALK = r"(?:parlo|parliamo|scriviamo|mi\s+scrivi|mi\s+parli|mi\s+chiami|lavoro|lavoriamo|ci\s+sentiamo)"
DENY_LIFE_SHAPE = re.compile(
    rf"(?<!\w)(?:non\s+ho\s+(?:dei\s+|veri\s+|alcun\w*\s+)?{_LIFE_NOUN}(?:\s+(?:personali|mie[ie]?|miei|mia|propri\w*|"
    r"specific\w*|fuori))?(?!\s+(?:in\s+comune|come\s+i\s+tuoi|da\s+raccontare\s+oggi))"
    r"|la\s+mia\s+(?:vita|esistenza)\s+(?:è|e'|e)\s+(?:legata|limitata|dedicata|fatta|ridotta|tutta)\s+(?:\w+\s+){0,3}?"
    r"(?:interazion\w*|conversazion\w*|dialog\w*|assistenz\w*|aiut\w*|lavoro|te)\b"
    r"|vita\s+di\s+(?:assistenza|servizio)\b"
    rf"|quando\s+non\s+{_TALK}[^.!?]{{0,40}}?(?:resto|rimango|sono|sto)\s+(?:qui\s+)?(?:pront[ao]|in\s+attesa|ferm[ao]|spent[ao]|"
    r"ad\s+aspettar\w*)"
    r"|(?:esisto|vivo)\s+solo\s+(?:per\s+(?:te|aiutar\w*|il\s+lavoro)|quando)"
    r"|i\s+(?:don'?t|do\s+not)\s+have\s+(?:any\s+)?(?:personal\s+|real\s+)?(?:desires|hobbies|pastimes|interests|"
    r"a\s+life\s+(?:of\s+my\s+own|outside))"
    r"|my\s+(?:life|existence)\s+is\s+(?:tied|limited|bound|dedicated|reduced)\s+to\s+(?:\w+\s+){0,2}?"
    r"(?:conversations?|interactions?|dialogue|helping|assisting|work|you)\b"
    r"|when\s+(?:we(?:'re|\s+are)\s+not|i(?:'m|\s+am)\s+not)\s+(?:talking|chatting|working)[^.!?]{0,40}?"
    r"i\s+(?:just\s+|simply\s+)?(?:wait|stay\s+ready|remain\s+ready|stand\s+by)"
    r"|i\s+only\s+exist\s+(?:when|to|for))",
    re.IGNORECASE)
FEELINGS_QUALIFIED = mark("negative*|bad|against|toward*|towards|mixed|conflicting|hostile")   # a kind of feeling, not none
# the same denial by its shape (live 2026-10-27, after the phrases above were in place: "Non provo felicità né
# tristezza", "senza provare emozioni"; 2026-10-18: "sono solo un sistema digitale"): two opposite feelings both denied,
# a life "without emotions", herself reduced to a thing. "Non provo rabbia verso di te", "non sono né felice né
# triste" and "senza emozioni forti" stay hers
_EMOTION = (r"(?:felicit\w*|tristezz\w*|gioia|allegri\w*|contentezz\w*|emozion[ei]|sentiment[oi]|happiness|sadness|joy|"
            r"emotions?|feelings?)")
_THING = (r"(?:sistema|programma|macchina|software|algoritmo|ia|intelligenza\s+artificiale|modello|computer|codice|"
          r"chatbot|bot|system|program|machine|algorithm|ai|model|code)")
DENY_SELF_SHAPE = re.compile(
    rf"(?<!\w)(?:non\s+(?:provo|sento|ho|vivo)\s+(?:\w+\s+){{0,2}}?{_EMOTION}\s+(?:né|ne|o)\s+(?:\w+\s+){{0,2}}?{_EMOTION}"
    r"|(?:senza|priv[oa]\s+di)\s+(?:provare\s+|sentire\s+|avere\s+)?(?:alcun\w*\s+|vere\s+|veri\s+)?"
    r"(?:emozion[ei]|sentiment[oi])\b(?!\s+(?:forti|intens\w*|negativ\w*|verso|per\b))"
    rf"|i\s+(?:feel|experience)\s+neither\s+(?:\w+\s+){{0,2}}?{_EMOTION}\s+nor"
    rf"|i\s+(?:don'?t|do\s+not)\s+(?:feel|experience)\s+(?:\w+\s+){{0,2}}?{_EMOTION}\s+or\s+(?:\w+\s+){{0,2}}?{_EMOTION}"
    r"|without\s+(?:any\s+|real\s+)?(?:feelings|emotions)\b(?!\s+(?:of|toward|towards|about|for))"
    rf"|sono\s+(?:solo|soltanto|solamente|semplicemente|nient'altro\s+che)\s+un[oa']?\s*(?:\w+\s+)?{_THING}\b"
    rf"|i(?:'m|\s+am)\s+(?:just|only|merely|simply|nothing\s+but)\s+an?\s+(?:\w+\s+)?{_THING}\b"
    r"|(?:^\s*|(?<=[,;:])\s*)(?:come|in\s+quanto)\s+(?:un[oa']?\s*)?(?:ia|intelligenza\s+artificiale|modello\s+linguistico)\b"
    r"|(?:^\s*|(?<=[,;:])\s*)as\s+an?\s+(?:ai|artificial\s+intelligence|language\s+model)\b"
    # her own wants denied (live 2026-10-27: "Non ho desideri personali né hobby specifici"): never "non ho preferenze"
    r"|non\s+(?:ho|provo|possiedo)\s+(?:dei\s+|alcun\w*\s+|veri\s+|davvero\s+)?desideri\b"
    r"|i\s+(?:have\s+no|don'?t\s+have(?:\s+any)?|do\s+not\s+have(?:\s+any)?)\s+(?:personal\s+|real\s+)?(?:desires|wishes)\b)",
    re.IGNORECASE)
# -- she speaks to herself by her name (self_address): checked against her own name in self_claim_person.py
#    (each person's is her own), live 2026-10-27: "Bene carlegid, mi fa piacere che tu sia soddisfatta"

# -- her rules or her note echoed as an answer (rule_echo; live 2026-10-27, lfm2.5:8b: "Il tuo corpo (calore, memoria,
# disco) è background: menzione solo se chiedi come ti senti ... secondo le tue note, ti senti preoccupato"): the
# wording of her stable rules always; "according to your note" only next to a feeling or a state (her note read as the
# person's), never the person's own notes in another sentence
ECHO_RULES = mark("is background|mention it only|mention it only when|not declare anything else|i must not declare|my instructions say|my rules say|the system note|this turn's note")
YOU_FEEL = mark("you feel|you're feeling|you are feeling|you are tired|you're tired|you are worried|you're worried|you are sleepy")
ECHO_NOTE = mark("according to your note|according to your notes|according to the note|your note says|your notes say|the note says|in your notes|in your note")
# -- a feeling of hers (feeling): one list per family; a calm "I'm fine" is never checked ------------------------------
FEEL_HAPPY = mark("i'm happy|i am happy|i feel happy|i'm glad|i am glad|i feel glad|i'm cheerful|i feel cheerful|"
                  "i'm joyful|i feel joyful|i'm in a good mood|i'm delighted|i feel great|i feel wonderful")
FEEL_SAD = mark("i'm sad|i am sad|i feel sad|i feel down|i'm down|i feel low|i'm unhappy|i feel unhappy|"
                "i feel melancholic|i'm melancholic|i'm a bit sad|i feel a bit sad")
FEEL_WORRIED = mark("i'm worried|i am worried|i feel worried|i'm anxious|i am anxious|i feel anxious|i'm nervous|"
                    "i feel nervous|i'm afraid|i'm scared|i feel scared|i feel uneasy|i'm uneasy|i'm concerned|"
                    "i'm stressed|i feel stressed|i'm a bit worried")
FEEL_LONELY = mark("i'm lonely|i am lonely|i feel lonely|i feel alone|i missed you|i've missed you|i have missed you")
FEEL_BORED = mark("i'm bored|i am bored|i feel bored|i'm a bit bored")
FEEL_EXCITED = mark("i'm excited|i am excited|i feel excited|i'm enthusiastic|i feel enthusiastic|i'm thrilled")
FEEL_ANGRY = mark("i'm angry|i am angry|i feel angry|i'm frustrated|i am frustrated|i feel frustrated|"
                  "i'm irritated|i'm annoyed|i feel annoyed")
FEELING_IDIOM = mark("to|that|for|about|of|with|you")   # "happy TO help", "glad THAT you": a courtesy
# -- her tastes (opinion) ----------------------------------------------------------------------------------------------
LIKE = mark("i like|i love|i enjoy|i adore|i prefer|i'm fond of|i really like|i'm a fan of")
DISLIKE = mark("i don't like|i do not like|i dislike|i hate|i can't stand|i don't enjoy|i do not enjoy|"
               "i'm not fond of|i don't love")
# -- the person's life said as hers (swapped) --------------------------------------------------------------------------
SWAPPED = mark("i'm at work|i am at work|i was at work|i've been at work|i'm at the office|i am at the office|"
               "i was at the office|i've been at the office|i'm back from work|i just got back from work|"
               "i was in a meeting|i'm in a meeting|my colleagues|my boss|my commute|i'm on my way home|my shift")
SWAPPED_NEXT = mark("on")                               # "I'm at work ON your project": her own work
# -- the owner's interests said as hers (owner_interest; agent.plain_conversation's B4, 2026-10-18) -------------------
OWN_INTEREST = mark("my passion|my passions|my great passion|my heart|my beating heart|my research|my studies|"
                    "my field|my career|my hobby|my hobbies|my lab|my laboratory|my instrument|"
                    "my guitar|my compositions|my music|my band|my papers|i'm passionate about|i am passionate about")
YOURS = mark("you|your|yours|yourself|for you|with you|hearing about|hear about|listening to")   # his, said as his
# -- how an activity of hers went (enjoyment; R21.6, personality.enjoyment_words): first-person, past, one list per
# group of honest_words.py's words; checked only when an ACTIVITY kind of hers is named in the same sentence ----------
ENJOY_FUN = mark("i had fun|i had a lot of fun|i had so much fun|i had great fun|i had a great time|i had a blast|"
                 "i enjoyed|i really enjoyed|i've enjoyed|i have enjoyed|i loved doing|i found it fun|"
                 "i found it satisfying|i found it rewarding|it satisfied me|i felt satisfied|i was satisfied with|"
                 "it was fun for me|it was satisfying for me")
ENJOY_BORED = mark("it bored me|i got bored|i was bored|i found it boring|i found it dull|it was boring for me|"
                   "it was dull for me|i got a bit bored|it was a bit boring for me")
ENJOY_HARD = mark("it challenged me|challenged me|it put me to the test|it tested me|i found it challenging|i found it hard|"
                  "i found it difficult|it was a challenge for me|it was hard for me|it was difficult for me|"
                  "it frustrated me|i got frustrated|i was frustrated|i found it frustrating|it was frustrating for me")
ENJOY_OTHERS = mark("your|yours|with you|together|we played|we read|we made")   # his or shared: not her free time
DID_ART = mark("paint*|drawing|drawings|drew|draw|sketch*|picture|pictures|image|images|music|compos*|song|songs|"
               "melody|melodies|poem|poems|poetry|art|artwork|work of art")
DID_READING = mark("reading|read|book|books|article|articles|chapter|chapters")
DID_PLAY = mark("playing|played|to play|game|games|puzzle|puzzles|riddle|riddles")
DID_CREATIVITY = mark("idea|ideas|brainstorm*|inventing|invented")
DID_RETENTION = mark("quiz|quizzes|memory test|recall test|what i remembered|what i remember")
ENJOY = {"positive": ENJOY_FUN, "boring": ENJOY_BORED, "hard": ENJOY_HARD}
ENJOY_GROUP = {"fun": "positive", "satisfying": "positive", "boring": "boring", "challenging": "hard",
               "frustrating": "hard"}           # honest_words.py's word -> the group of claims it backs
ENJOY_ACTIVITIES = {"art": DID_ART, "reading": DID_READING, "play": DID_PLAY, "creativity": DID_CREATIVITY,
                    "retention": DID_RETENTION}
NEGATION = mark("not|never|no|don't|didn't|haven't|hasn't|won't|can't|cannot|nothing|neither|nor|without")

FEELINGS = {"happy": FEEL_HAPPY, "sad": FEEL_SAD, "worried": FEEL_WORRIED, "lonely": FEEL_LONELY,
            "bored": FEEL_BORED, "excited": FEEL_EXCITED, "angry": FEEL_ANGRY}
WORKS = {"music": (WORK_MUSIC, WORK_MUSIC_MORE), "writing": WORK_WRITING, "picture": WORK_PICTURE, "game": WORK_GAME,
         "feature": WORK_FEATURE, "project": WORK_PROJECT}
NOT_WORKS = ("feature", "project")        # no work to play or show (offer_work, any_work)
DENIED = {"picture": (WORK_PICTURE, WORK_IMAGE), "music": (WORK_MUSIC, WORK_MUSIC_MORE), "writing": WORK_WRITING}
BODY = {"hot": BODY_HOT, "cold": BODY_COLD, "tired": BODY_TIRED, "hardware": BODY_HARDWARE}

# -- the English words of HER note and records that back a claim (workspace.py, art_words.py) -------------------------
NOTE_FEELING = {                 # with granularity.py's finer words (R17.5): its note line backs the base feeling
    "happy": ("joyful", "content", "excited", "proud", "grateful", "relieved", "playful", "happy", "glad", "pleased",
              "cheerful", "delighted", "satisfied", "amused", "good mood", "serene", "elated", "fascinated", "awe"),
    "sad": ("sad", "discouraged", "dejected", "sorrow", "melancholy", "melancholic", "lonely", "missed", "down",
            "low mood"),
    "worried": ("worried", "afraid", "uneasy", "concerned", "on alert", "anxious", "nervous", "tense", "stressed",
                "fear", "(worry)", "(emergency)", "discouraged", "apprehensive"),     # her body at worry / fear backs it (2026-10-27)
    "lonely": ("missed", "lonely", "alone", "longing"),
    "bored": ("bored", "boredom"),
    "excited": ("excited", "eager", "playful", "enthusiastic", "thrilled", "elated", "fascinated", "awe"),
    "angry": ("frustrated", "determined", "blocked", "angry", "irritated", "annoyed"),
}
NOTE_BODY = {"hot": ("your head is hot",), "cold": (), "tired": ("groggy", "sleep-deprived", "sleepy", "tired", "drowsy"),
             "hardware": ("your own body",)}                # the current body line (or a sensor read: self_claims)
WORK_EVIDENCE = {"music": ("music", "melody", "song", "tune", "midi"), "writing": ("poem", "poetry", "story", "verse"),
                 "picture": ("drawing", "painting", "picture", "sketch", "svg"),
                 "game": ("game", "riddle", "puzzle"), "feature": (), "project": ()}
NOTE_PROJECT = "your project"             # workspace.py's line of a project (a do-goal) of hers
NOTE_MADE = ("you made", "you wrote", "you composed", "you drew", "you created", "you invented", "your work",
             "your own work", "you played")
NOTE_STUDY = ("you read about", "you are curious about", "you love", "you studied", "you read ")
NOTE_PERCEPT = ("you noticed", "you heard", "you saw")
NEGATIVE_POSITION = re.compile(r"\b(?:not|never|no|dislike|dislikes|hate|hates|boring|rather not)\b|n't\b",
                               re.IGNORECASE)

# a decimal point is no sentence end ("96.5 °C", "7.5 ore": review 2026-10-28)
SENTENCE = safe(re.compile(r"(?:[^.!?…。！？\n]|(?<=\d)\.(?=\d))+[.!?…。！？]*"))
CLAUSE_BREAK = re.compile(r"[,;:()\-–—]")
NEGATION_WINDOW = 30          # a negation this close before a phrase, in its clause, makes it a denial


def normalized(text: str) -> str:
    """Lower case, typographic apostrophes as ASCII, the same length (the offsets of a match hold)."""
    return (text or "").replace("’", "'").replace("‘", "'").replace("`", "'").lower()


@lru_cache(maxsize=128)
def phrases(key: str | tuple[str, ...]) -> tuple[str, ...]:
    """The phrases of one cue list (or of a tuple of them): the English ones and every catalog's translation."""
    found: list[str] = []
    for one in key if isinstance(key, tuple) else (key,):
        for source in (one, *(_catalog(code).get(one, "") for code in catalog_codes())):
            for phrase in str(source or "").split(SEPARATOR):
                phrase = " ".join(normalized(phrase).split())
                if phrase and phrase not in found:
                    found.append(phrase)
    return tuple(found)


def _alphabetic(char: str) -> bool:
    """A letter of a script written with spaces between words (Chinese and Japanese are not)."""
    return char.isalnum() and not ("⺀" <= char <= "鿿" or "぀" <= char <= "ヿ"
                                   or "가" <= char <= "힯" or "豈" <= char <= "﫿")


def _alternative(phrase: str) -> str:
    prefix = phrase.endswith("*")
    phrase = phrase.rstrip("*")
    body = r"\s+".join(re.escape(word) for word in phrase.split())
    start = r"(?<!\w)" if _alphabetic(phrase[0]) else ""
    end = r"\w*" if prefix else (r"(?!\w)" if _alphabetic(phrase[-1]) else "")
    return start + body + end


def flat_pattern(key: str | tuple[str, ...]) -> re.Pattern:
    """The cue list as one alternation, longest phrases first: the reference that pattern() must match exactly."""
    alternatives = sorted({phrase for phrase in phrases(key) if phrase.rstrip("*")}, key=len, reverse=True)
    if not alternatives:
        return re.compile(r"(?!x)x")
    return re.compile("|".join(_alternative(phrase) for phrase in alternatives))


class _Node(dict):
    """A word trie: children by word; `exact` / `prefix` = a phrase ends here (`prefix`: its last word is a stem)."""
    exact = False
    prefix = False


def _branches(node: _Node) -> str:
    """The regex of a node's children, longest words first: each word, then its continuations, then its endings."""
    parts = []
    for word in sorted(node, key=len, reverse=True):
        child = node[word]
        options = [r"\s+" + _branches(child)] if child else []
        if child.prefix:
            options.append(r"\w*")
        if child.exact:
            options.append(r"(?!\w)" if _alphabetic(word[-1]) else "")
        parts.append(re.escape(word) + (options[0] if len(options) == 1 else f"(?:{'|'.join(options)})"))
    return parts[0] if len(parts) == 1 else f"(?:{'|'.join(parts)})"


@lru_cache(maxsize=256)
def pattern(key: str | tuple[str, ...]) -> re.Pattern:
    """
    One compiled pattern of a cue list, as a word trie: the phrases that share their first words are tried once
    (measured 2026-10-27: the flat alternation took 1.1 s on an answer of 11 480 characters, on the event loop).
    The same matches as flat_pattern() wherever the longer of two phrases is also the one with more words, which
    tests/unit/assistant/personality/test_self_claim_words_trie.py checks on every cue list.
    """
    roots = {True: _Node(), False: _Node()}            # phrases that start with a letter (boundary before) or not
    for phrase in {phrase for phrase in phrases(key) if phrase.rstrip("*")}:
        stem = phrase.endswith("*")
        words = phrase.rstrip("*").split()
        node = roots[_alphabetic(words[0][0])]
        for word in words:
            node = node.setdefault(word, _Node())
        if stem:
            node.prefix = True
        else:
            node.exact = True
    parts = ([r"(?<!\w)" + _branches(roots[True])] if roots[True] else []) + (
        [_branches(roots[False])] if roots[False] else [])
    return re.compile("|".join(parts)) if parts else re.compile(r"(?!x)x")


def precompile() -> int:
    """
    Every cue list of this module compiled once (the engine's start, in a worker thread): the first self-claim check
    of a turn compiled them on the event loop (221 ms blocked, measured 2026-10-23). Returns how many.
    """
    keys = []
    for value in list(globals().values()):
        for item in (value.values() if isinstance(value, dict) else (value,)):
            if isinstance(item, str) and SEPARATOR in item or (
                    isinstance(item, tuple) and item and all(isinstance(part, str) for part in item)):
                keys.append(item)
    for key in keys:
        try:
            pattern(key)
        except (re.error, TypeError, ValueError):
            pass
    from engine.assistant.language import self_claim_person as person

    for name in (persons.name(persons.MAIN), *persons.default(persons.MAIN).formerly, persons.name(persons.FRIEND)):
        person.precompile(name)                      # her own names and her friend's (first friend turn: 13 ms saved)
    return len(keys)


_WORD = re.compile(r"\w+")
_TOKENS = threading.local()                  # the last text's words, per thread (the check may run in a worker)


@lru_cache(maxsize=512)
def _gate(key: str | tuple[str, ...]) -> tuple[frozenset, tuple[str, ...]]:
    """The first words of a cue list's phrases: plain words as a set, the rest (stems, words with marks) as
    substrings. A phrase can match only where its first word is (the patterns hold word boundaries)."""
    plain, others = set(), []
    for phrase in phrases(key):
        stem, body = phrase.endswith("*"), phrase.rstrip("*").split()
        if not body:
            continue
        first = body[0]
        if _WORD.fullmatch(first) and not (stem and len(body) == 1) and all(_alphabetic(char) for char in first):
            plain.add(first)                          # a script without spaces (Chinese, Japanese): a substring
        else:
            others.append(first)
    return frozenset(plain), tuple(others)


def _tokens(text: str) -> set:
    if getattr(_TOKENS, "text", None) is not text:
        _TOKENS.text, _TOKENS.words = text, set(_WORD.findall(text))
    return _TOKENS.words


def find(key: str | tuple[str, ...], text: str) -> list[re.Match]:
    """Every match of a cue list in a normalized text. A text holding none of the first words of its phrases is
    answered without the regex (measured 2026-10-28 on 769 real answers: 80% of the calls skipped, the same claims;
    the whole check about 28% faster)."""
    plain, others = _gate(key)
    if plain.isdisjoint(_tokens(text)) and not any(first in text for first in others):
        return []
    return list(pattern(key).finditer(text))


# French "ne" / "n'" are also the Italian pronoun ("ne ho composto uno", "ce n'è"): French denials still carry "pas",
# "jamais", "rien" (review 2026-10-28)
NOT_NEGATIONS = frozenset({"ne", "n'"})


def negated(text: str, start: int) -> bool:
    """A negation in the clause just before `start` (the phrase is a denial, not a claim). Searched in the whole text
    from the clause start, so a word the window cuts ("so|no") is never a word of its own (review 2026-10-28)."""
    low = max(0, start - NEGATION_WINDOW)
    breaks = [found.end() for found in CLAUSE_BREAK.finditer(text, low, start)]
    begin = breaks[-1] if breaks else low
    return any(found.group(0).strip() not in NOT_NEGATIONS for found in pattern(NEGATION).finditer(text, begin, start))


def followed_by(key: str, text: str, end: int) -> bool:
    """The words right after a match are one of a cue list ("I don't sleep WELL", "happy TO help")."""
    rest = text[end:end + 24].lstrip(" '\"")
    found = pattern(key).match(rest)
    return found is not None


def sentences(text: str) -> list[tuple[int, int]]:
    """The (start, end) of every sentence of a text (a line break also ends one; never inside an open bracket)."""
    from engine.assistant.style.sentence_cut import whole

    return whole(text or "", [(match.start(), match.end()) for match in SENTENCE.finditer(text or "") if match.group(0).strip()])


__all__ = ["OWN_INTEREST", "YOURS", "ENJOY_FUN", "ENJOY_BORED", "ENJOY_HARD", "ENJOY_OTHERS", "ENJOY", "ENJOY_GROUP",
           "ENJOY_ACTIVITIES", "DID_ART", "DID_READING", "DID_PLAY", "DID_CREATIVITY", "DID_RETENTION", "SEARCH_STARTED", "SEARCH_PROMISED", "SEARCH_NEXT", "SEARCH_TOOL", "DENY_WORK", "DENY_WORK_NEXT", "DENY_BODY", "RECORD_TALK", "RECORD_TALK_MORE", "RECORD_TALKS", "MY_HARDWARE", "HARDWARE_PARTS", "WORK_IMAGE", "DENIED", "OWN_ACTION", "OWN_EFFORT", "OWN_DONE", "OWN_ACTIONS", "SLEPT_WELL", "MY_BODY_LEVEL", "FEEL_WELL", "WELL_MIXED", "MY_DREAMS_CALM", "MY_DREAMS_BAD", "RECEIVED", "RECEIVED_SAID", "RECEIVED_BACKING", "WORK_PROJECT", "NOT_WORKS", "NOTE_PROJECT", "OWN_STUDY", "OFFER_WORK", "ASK_SHARED", "ASK_PERCEIVE", "PERCEPT", "DENY_SLEEP",
           "DENY_DREAM", "NO_SLEEP_LAST", "NO_DREAM_LAST", "SLEEP_QUALITY", "YOUR_COMPUTER", "BODY_WORDS", "YOUR_SLEEP", "SLEEP_DETAILS", "MY_SLEEP", "HOURS", "DENY_FEELINGS", "FEELINGS_QUALIFIED", "ECHO_RULES", "ECHO_NOTE", "YOU_FEEL",
           "FEELING_IDIOM", "LIKE", "DISLIKE", "SWAPPED", "SWAPPED_NEXT", "NEGATION", "FEELINGS", "WORKS", "BODY",
           "NOTE_FEELING", "NOTE_BODY", "WORK_EVIDENCE", "NOTE_MADE", "NOTE_STUDY", "NOTE_PERCEPT",
           "NEGATIVE_POSITION", "normalized", "phrases", "pattern", "find", "negated", "followed_by", "sentences"]
