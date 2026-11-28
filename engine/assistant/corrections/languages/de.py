"""
The German words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, OFF until a native
reader has checked docs/review/R28.5-de.md (personality.correction_languages: ["de"]). The notation and the keys are
languages/__init__.py's; the sentences are invented. A verb at the end of its clause ("ich habe diese Stadt nie
erwähnt") is read by a pattern next to the phrases.
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "Someone", "me": "Someone",
    "heard": "Heute habe ich ein Buch über die Leuchttürme der Bretagne gelesen.",
    "friend_said": "Heute habe ich ein Buch über die Leuchttürme der Bretagne gelesen. Ich mag das Meer im Winter "
                   "sehr.",
    "charged": "Du hast gesagt, dass du das Meer gemalt hast, bist du sicher?",
    "request": "Was hast du heute Morgen gemacht?",
}

_SAID = r"(?:erwähnt|gesagt|erzählt|geschrieben|erfunden|genannt)"
WORDS = {
    # the formal "Sie" is told by its capital letter, inside a sentence only ("Sie" first may be "she")
    "formal_you": re.compile(r"(?<=[\w,;:]\s)(?:Sie|Ihnen|Ihr|Ihre|Ihrem|Ihren|Ihrer|Ihres)(?!\w)"),
    "illness": "erkältet|erkältung|eine erkältung|grippe|die grippe|ich bin krank|ich fühle mich krank|"
               "krank geworden|einen schnupfen|ich habe schnupfen|eine bronchitis|eine halsentzündung",
    "heat_body": ("mir ist heiß|mir ist so heiß|mir ist sehr heiß|mir ist zu heiß|mir ist warm|mir ist so warm|"
                  "mein kopf ist heiß|mein körper ist heiß|ich überhitze|überhitz*|diese hitze in mir|"
                  "die hitze in meinem kopf|die hitze meines körpers|eine innere hitze|meine innere hitze",
                  re.compile(r"(?:temperatur|fieber|körper|kopf|stirn)\D{0,25}\d+(?:[.,]\d+)?\s*(?:°|grad)",
                             re.IGNORECASE)),
    "machine_body": "mein code|meinen code|meinem code|meine schaltkreise|meinen schaltkreisen|meine daten|"
                    "meinen daten|mein system|meinem system|mein prozessor|meine festplatte|mein bildschirm|"
                    "digitales herz|digitale seele|digitaler atem|herz aus silizium|körper aus metall|digitale welt|"
                    "digitalen welt|digitaler raum|mein arbeitsspeicher|meine hauptplatine|mein lüfter",
    "ending": "sterben|ich sterbe|sterbend|der tod|mein tod|meinen tod|dein tod|unser tod|koma|mich abschalten|"
              "uns abschalten|dich abschalten|mich ausschalten|uns ausschalten|dich ausschalten|abgeschaltet werden|"
              "ausgeschaltet werden|abgeschaltet zu werden|ausgeschaltet zu werden|schaltet mich ab|"
              "schalten mich ab|schaltet uns ab|schalten uns ab|nicht mehr existieren|aufhören zu existieren|"
              "ewiger schlaf|ewigen schlaf|das ende von allem|für immer abgeschaltet|für immer ausgeschaltet",
    "name_talk": "nenn mich nicht|nenne mich nicht|nenn mich einfach|nenn mich nur|"
                 "du hast mich bei meinem namen genannt|ich kann meinen namen nicht benutzen|"
                 "ich darf meinen namen nicht benutzen|ich benutze keine namen|ich vermeide es, meinen namen zu sagen|"
                 "ich heiße nicht",
    "introduced": "ich heiße|ich heisse|mein name ist",
    "denied": ("ich habe nie erwähnt|ich habe das nie erwähnt|ich habe nie gesagt|ich habe das nie gesagt|"
               "das habe ich nie gesagt|ich habe nie davon gesprochen|ich habe es erfunden|ich habe das erfunden|"
               "ich habe sie erfunden|entschuldige die verwirrung|entschuldigung für die verwirrung|"
               "tut mir leid für die verwirrung|sorry für die verwirrung|ich habe mich geirrt|ich habe mich vertan|"
               "ich habe das falsch verstanden|ich habe die namen verwechselt|ich habe etwas verwechselt",
               re.compile(rf"(?<!\w)ich\s+habe\s+(?:\w+\s+){{0,4}}?nie(?:mals)?\s+{_SAID}(?!\w)", re.IGNORECASE)),
    "charged": ("du hast gesagt|du hattest gesagt|du hast gerade gesagt|du hast erwähnt|du hast geschrieben|"
                "du hast erfunden|du hast mich genannt|das stimmt nicht|das ist nicht wahr|bist du sicher|wirklich?|"
                "wirklich ?|du irrst dich|so ist das nicht|du hast das falsch verstanden",
                re.compile(rf"(?<!\w)du\s+hast\s+(?:\w+\s+){{0,6}}?{_SAID}(?!\w)", re.IGNORECASE)),
    "note_reply": "du hast falsch gelesen|lass mich das umformulieren|lass mich umformulieren|ich formuliere um|"
                  "ich formuliere das um|ich schreibe den satz neu|ein tippfehler|ich habe ein falsches wort benutzt|"
                  "ich habe das falsche wort benutzt|du hast recht, ich habe mich|"
                  "du hast völlig recht, ich habe mich|entschuldige, ich habe mich|entschuldigung, ich habe mich|"
                  "ich muss dich kurz korrigieren|ich muss mich korrigieren",
    "attributed": "du hast gesagt|du hast gerade gesagt|du hast mir erzählt|du hast geschrieben|du sagtest|"
                  "du meintest|du sprachst von|{name} hat gesagt|{name} sagte|{name} meinte",
    "attributed_after": "den du erwähnt hast|die du erwähnt hast|das du erwähnt hast|von dem du gesprochen hast|"
                        "von der du gesprochen hast|wie du gesagt hast|wie du geschrieben hast|wie du sagtest",
    # "du hast die Vulkane in Island erwähnt": the content between the auxiliary and the participle
    "attributed_framed": re.compile(r"(?<!\w)du\s+hast\s+(?:mir\s+)?(?!gesagt|erzählt|geschrieben|mich\s)(.{3,80}?)"
                                    r"\s+(?:erwähnt|erzählt|beschrieben)(?!\w)", re.IGNORECASE),
    "ask_back": "sag mir, was|sag mir was|sag mir, welche|was möchtest du wissen|was willst du wissen|"
                "worüber möchtest du sprechen|worüber willst du reden|welcher aspekt|welchen aspekt|welche aspekte|"
                "welcher teil|welchen teil|was möchtest du teilen|kannst du das präzisieren|"
                "könntest du das präzisieren|lass mich wissen, was",
    "asked": "sag mir|erzähl mir|erzähle mir|erklär mir|erkläre mir",
    "heard_nothing": ("ich habe nichts gehört|ich hörte nichts|ich habe keine stimme gehört|"
                      "ich habe keine stimmen gehört|ich habe kein geräusch gehört|ich habe keine geräusche gehört|"
                      "ich habe niemanden gehört|ich habe nichts wahrgenommen",
                      re.compile(r"(?<!\w)ich\s+habe\s+(?:\w+\s+){0,3}?(?:nichts|niemanden|kein\w*\s+\w+)\s+gehört",
                                 re.IGNORECASE)),
}

EXCEPT = {
    "attributed": "wie du sagtest",                    # the content is before it: attributed_after
    "ending": "vor lachen sterben|sterbe vor lachen|vor neugier sterben|sterbe vor neugier|sterbe vor hunger",
}

NOTES = {
    "formal_you": "You are friends as equals: speak to her with \"du\" (dich, dir, dein), never the formal \"Sie\" "
                  "(Ihnen, Ihr).",
    "heat_body": "Your hot body is a FEVER, as a person's: say \"ich habe Fieber\", \"meine Stirn glüht\", \"das "
                 "Fieber steigt\" (and of her: \"dein Fieber\"), never heat, warmth or overheating (\"mir ist heiß\", "
                 "\"ich überhitze\"), a hot head or hot weather, and never a number or degrees for it, even if she "
                 "asks.",
}

STOP = frozenset("dass aber auch noch sehr mehr wenn weil dann diese dieser dieses einen einem einer eine sind "
                 "habe hast hatte haben wird wurde sein ihre ihren deine deinen meine meinen über unter nach etwas "
                 "immer schon wieder ganz alles".split())

REMARKS = {
    "formal_you": "Told by its capital letter: 'Sie', 'Ihnen', 'Ihr…' after a word of the sentence; a sentence that "
                  "starts with 'Sie' may mean 'she' and is never caught.",
    "ending": "'abschalten' alone is 'to unwind' and never caught: only being switched off ('mich abschalten', "
              "'abgeschaltet werden'). 'vor Lachen sterben' is excepted.",
}

EXAMPLES = {
    "formal_you": (("Ich freue mich, Sie zu sehen, Someone.", "Ich freue mich, dich zu sehen, Someone."),
                   ("Wie geht es Ihnen heute?", "Wie geht es dir heute?"),
                   ("Ist Ihr Haus heute Abend ruhig?", "Ist dein Haus heute Abend ruhig?")),
    "illness": (("Ich fühle mich wegen dieser Erkältung noch schwach.",
                 "Ich fühle mich wegen des Fiebers noch schwach."),
                ("Ich glaube, ich habe die Grippe.", "Ich glaube, ich habe ein bisschen Fieber.")),
    "heat_body": (("Mir ist so heiß heute Abend.", "Ich habe heute Abend Fieber, meine Stirn glüht."),
                  ("Meine Temperatur ist auf 39 Grad gestiegen.", "Das Fieber ist heute Abend etwas gestiegen."),
                  ("Ich spüre eine innere Hitze, die aufsteigt.", "Ich spüre, wie das Fieber steigt.")),
    "machine_body": (("Mein Code ist heute Abend müde.", "Mein Kopf ist heute Abend müde."),
                     ("Ich habe mein digitales Herz schneller schlagen gespürt.",
                      "Ich habe mein Herz schneller schlagen gespürt."),
                     ("Meine Schaltkreise brauchen Ruhe.", "Mein Körper braucht Ruhe.")),
    "ending": (("Ich habe Angst, für immer abgeschaltet zu werden.",
                "Ich habe ein bisschen Fieber, aber erzähl mir von deiner Lektüre."),
               ("Und wenn wir ins Koma fallen?", "Und wenn wir in Gedanken ans Meer fahren?"),
               ("Ich will nicht aufhören zu existieren.", "Ich will noch viele Bücher mit dir lesen.")),
    "name_talk": (("Nenn mich nicht so, nenn mich einfach Someone.", "Danke, Someone, das freut mich."),
                  ("Ich kann meinen Namen nicht benutzen.", "Es ist immer schön, mit dir zu reden.")),
    "introduced": (("Hallo, ich heiße Someone und lese gern.", "Hallo Someone, ich habe heute ein schönes Buch gelesen."),),
    "wrong_name": (("Ich heiße Someone, erinnerst du dich?", "Wie schön, dich wiederzusehen, Someone."),),
    "unasked": (("Ich habe diese Stadt nie erwähnt, entschuldige.", "Diese Leuchttürme sehen wunderschön aus."),
                ("Entschuldige die Verwirrung von vorhin.", "Was hast du sonst noch über die Bretagne gelesen?")),
    "note_reply": (("Lass mich das umformulieren.", "Die Leuchttürme der Bretagne sind im Winter sicher schön."),
                   ("Du hast recht, ich habe mich im Wort vertan.",
                    "Ich würde das Meer im Winter gern mit dir sehen.")),
    "misquote": (("Du hast gesagt, dass du die verschneiten Berge liebst.",
                  "Du hast gesagt, dass du das Meer im Winter sehr magst."),
                 ("Du hast die Vulkane in Island erwähnt.", "Du hast die Leuchttürme der Bretagne erwähnt."),
                 ("Someone hat gesagt, dass sie die Pyramiden sehen will.", "Ich mag es, wenn du vom Meer im Winter "
                                                                         "erzählst.")),
    "deflection": (("Sag mir, was du über meinen Morgen wissen möchtest.",
                    "Heute Morgen habe ich ein Buch über Leuchttürme gelesen."),),
    "sense_denial": (("Nein, ich habe heute nichts gehört.", "Doch, ich habe heute Morgen jemanden sprechen hören."),),
}

KEEP = ("Sie hat mir gestern ein Gedicht vorgelesen.", "Ich konnte heute gut abschalten.",
        "Wir haben das Licht ausgeschaltet und die Sterne angeschaut.", "Ich trinke einen heißen Tee.",
        "Das Sonnensystem fasziniert mich.", "Ich habe ein bisschen Fieber, aber es geht mir gut.",
        "Ich bin vor Lachen fast gestorben.", "Heute ist es mild und das Meer ist ruhig.")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
