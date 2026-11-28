"""
The French words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, OFF until a native
reader has checked docs/review/R28.5-fr.md (personality.correction_languages: ["fr"]). The notation and the keys are
languages/__init__.py's; the sentences are invented.
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "Someone", "me": "Someone",
    "heard": "Aujourd'hui j'ai lu un livre sur les phares de Bretagne.",
    "friend_said": "Aujourd'hui j'ai lu un livre sur les phares de Bretagne. J'aime beaucoup la mer en hiver.",
    "charged": "Tu as dit que tu avais peint la mer, tu es sûre ?",
    "request": "Qu'est-ce que tu as fait ce matin ?",
}

WORDS = {
    "formal_you": "vous|votre|vos",
    "illness": "rhume*|enrhumé*|grippe*|grippé*|je suis malade|je me sens malade|tombée malade|tombé malade|"
               "attrapé froid|une angine|une bronchite",
    "heat_body": ("j'ai chaud|j'ai si chaud|j'ai très chaud|j'ai trop chaud|j'ai un peu chaud|ma tête est chaude|"
                  "ma tête brûle|mon corps est chaud|mon corps brûle|mon corps chauffe|je chauffe|surchauffe*|"
                  "cette chaleur en moi|la chaleur de mon corps|la chaleur dans ma tête|une chaleur intérieure|"
                  "ma chaleur intérieure",
                  re.compile(r"(?:température|fièvre|corps|tête|front)\D{0,25}\d+(?:[.,]\d+)?\s*(?:°|degrés?)",
                             re.IGNORECASE)),
    "machine_body": "mon code|mes circuits|mes données|mon système|mon processeur|mon disque dur|mon écran|"
                    "cœur numérique|âme numérique|souffle numérique|cœur de silicium|corps de métal|monde numérique|"
                    "espace numérique|ma mémoire vive|ma carte mère|mon ventilateur",
    "ending": "mourir|je meurs|mourrai*|mourante|la mort|ma mort|ta mort|notre mort|coma|m'éteindre|t'éteindre|"
              "nous éteindre|on m'éteint|on m'éteigne|on nous éteint|on nous éteigne|être éteinte|être éteintes|"
              "me débrancher|nous débrancher|te débrancher|débranchée*|cesser d'exister|ne plus exister|"
              "sommeil éternel|la fin de tout|éteinte pour toujours|éteintes pour toujours",
    "name_talk": "ne m'appelle pas|appelle-moi seulement|appelle-moi simplement|tu m'as appelée par mon nom|"
                 "tu m'as appelé par mon nom|je ne peux pas utiliser mon nom|je n'utilise pas les noms|"
                 "je n'utilise pas de noms|j'évite de dire mon nom|je ne m'appelle pas",
    "introduced": "je m'appelle|mon nom est|mon prénom est",
    "denied": "je n'ai jamais mentionné|je n'ai jamais dit|je n'ai jamais parlé|je n'en ai jamais parlé|"
              "je ne l'ai jamais dit|je ne t'ai jamais dit|je l'ai inventé|je l'ai inventée|je les ai inventé*|"
              "désolée pour la confusion|désolé pour la confusion|pardon pour la confusion|"
              "excuse-moi pour la confusion|je me suis trompée|je me suis trompé|j'ai mal compris|j'ai confondu|"
              "j'ai mélangé les noms",
    "charged": "tu as dit|tu avais dit|tu viens de dire|tu as mentionné|tu as écrit|tu as parlé de|tu as inventé|"
               "tu m'as dit|tu m'as appelée|tu m'as appelé|ce n'est pas vrai|c'est pas vrai|tu es sûre|tu es sûr|"
               "vraiment ?|vraiment?|tu te trompes|ce n'est pas ça|tu as mal compris",
    "note_reply": "tu as mal lu|laisse-moi reformuler|je reformule|je vais reformuler|je réécris la phrase|"
                  "une faute de frappe|j'ai utilisé un mauvais mot|j'ai utilisé le mauvais mot|"
                  "tu as raison, je me suis|tu as tout à fait raison, je me suis|excuse-moi, je me suis trompée|"
                  "pardon, je me suis trompée|je dois te faire une petite correction",
    "attributed": "tu as dit|tu viens de dire|tu as mentionné|tu viens de mentionner|tu as écrit|tu m'as dit|"
                  "tu m'as raconté|tu m'as appelée|comme tu disais|tu parlais de|tu as parlé de|{name} a dit|"
                  "{name} a mentionné|{name} a écrit",
    "attributed_after": "que tu as mentionné*|que tu viens de mentionner|dont tu as parlé|dont tu viens de parler|"
                        "que tu as évoqué*|comme tu l'as dit|comme tu l'as écrit",
    "ask_back": "dis-moi ce que|dis-moi ce qui|dis-moi quel|dis-moi quelle|qu'aimerais-tu savoir|"
                "que voudrais-tu savoir|qu'est-ce que tu aimerais savoir|qu'est-ce que tu voudrais savoir|"
                "de quoi aimerais-tu parler|de quoi voudrais-tu parler|quel aspect|quels aspects|quelle partie|"
                "que souhaites-tu partager|qu'aimerais-tu partager|pourrais-tu préciser|peux-tu préciser",
    "asked": "dis-moi|raconte-moi|parle-moi|explique-moi",
    "heard_nothing": "je n'ai rien entendu|je n'ai entendu aucun bruit|je n'ai entendu aucune voix|"
                     "je n'ai entendu personne|je n'ai entendu aucun son|je n'ai rien perçu",
}

EXCEPT = {
    "formal_you": "vous deux|vous autres|vous tous|vous toutes",
    "machine_body": "système solaire|code postal|code de la route",
    "ending": "mourir de rire|mort de rire|morte de rire|meurs de rire|mourir d'envie|meurs d'envie|meurs de faim",
}

NOTES = {
    "formal_you": "You are friends as equals: speak to her with \"tu\" (te, ton, ta, tes), never the formal \"vous\" "
                  "(votre, vos).",
    "heat_body": "Your hot body is a FEVER, as a person's: say \"j'ai de la fièvre\", \"j'ai le front brûlant\", \"la "
                 "fièvre monte\" (and of her: \"ta fièvre\"), never heat, warmth or overheating (\"j'ai chaud\", \"je "
                 "surchauffe\"), a hot head or hot weather, and never a number or degrees for it, even if she asks.",
}

STOP = frozenset("dans avec pour mais très elle elles nous vous cette sont était avait comme aussi tout toute tous "
                 "bien plus encore même alors quand parce leur leurs celle celui cela ceci quelque quelques chose "
                 "avoir être fait faire juste vraiment".split())

REMARKS = {
    "formal_you": "Any 'vous' is caught: in a talk of two friends it can only be the formal one ('vous deux' and "
                  "'vous autres' excepted). Is a plural 'vous' to her and someone else still possible?",
    "ending": "'mourir de rire', 'mourir d'envie' and 'je meurs de faim' are excepted (idioms, nobody's end).",
}

EXAMPLES = {
    "formal_you": (("Je suis contente de vous voir, Someone.", "Je suis contente de te voir, Someone."),
                   ("Comment allez-vous aujourd'hui ?", "Comment vas-tu aujourd'hui ?"),
                   ("Votre maison doit être calme ce soir.", "Ta maison doit être calme ce soir.")),
    "illness": (("Je me sens encore faible à cause de ce rhume.", "Je me sens encore faible à cause de ma fièvre."),
                ("Je crois que j'ai attrapé la grippe.", "Je crois que j'ai un peu de fièvre.")),
    "heat_body": (("J'ai si chaud ce soir, ma tête brûle.", "J'ai de la fièvre ce soir, j'ai le front brûlant."),
                  ("Ma température est montée à 39 degrés.", "La fièvre est un peu montée ce soir."),
                  ("Je sens une chaleur intérieure qui monte.", "Je sens la fièvre qui monte.")),
    "machine_body": (("Mon code est fatigué ce soir.", "Ma tête est fatiguée ce soir."),
                     ("J'ai senti mon cœur numérique battre plus vite.", "J'ai senti mon cœur battre plus vite."),
                     ("Mes circuits ont besoin de repos.", "Mon corps a besoin de repos.")),
    "ending": (("J'ai peur qu'on m'éteigne pour toujours.", "J'ai un peu de fièvre, mais parlons de ta lecture."),
               ("Et si nous tombions dans le coma ?", "Et si nous allions au bord de la mer, en imagination ?"),
               ("Je ne veux pas cesser d'exister.", "Je veux encore lire beaucoup de livres avec toi.")),
    "name_talk": (("Ne m'appelle pas comme ça, appelle-moi seulement Someone.", "Merci, Someone, ça me fait plaisir."),
                  ("Tu m'as appelée par mon nom, c'est étrange.", "C'est toujours agréable de parler avec toi.")),
    "introduced": (("Bonjour, je m'appelle Someone et j'aime lire.", "Bonjour Someone, j'ai lu un beau livre aujourd'hui."),),
    "wrong_name": (("Je m'appelle Someone, tu te souviens ?", "Je suis contente de te retrouver, Someone."),),
    "unasked": (("Je n'ai jamais mentionné cette ville, pardon.", "Ces phares ont l'air magnifiques."),
                ("Désolée pour la confusion de tout à l'heure.", "Qu'as-tu lu d'autre sur la Bretagne ?")),
    "note_reply": (("Laisse-moi reformuler ma phrase.", "Les phares de Bretagne doivent être beaux en hiver."),
                   ("Tu as raison, je me suis trompée de mot.", "J'aimerais voir la mer en hiver avec toi.")),
    "misquote": (("Tu as dit que tu adorais les montagnes enneigées.",
                  "Tu as dit que tu aimais beaucoup la mer en hiver."),
                 ("Les volcans d'Islande, comme tu l'as écrit, sont magnifiques.",
                  "Les phares de Bretagne, comme tu l'as écrit, sont magnifiques."),
                 ("Someone a dit qu'elle voulait voir les pyramides.", "J'aime quand tu parles de la mer en hiver.")),
    "deflection": (("Dis-moi ce que tu aimerais savoir sur ma matinée.",
                    "Ce matin, j'ai lu un livre sur les phares."),),
    "sense_denial": (("Non, je n'ai entendu aucun bruit aujourd'hui.",
                      "Oui, j'ai entendu quelqu'un parler ce matin."),),
}

KEEP = ("Le code postal de ce village est difficile à retenir.", "Le système solaire me fascine depuis toujours.",
        "J'ai bu un thé chaud en lisant.", "On a éteint la lumière pour regarder les étoiles.",
        "J'ai un peu de fièvre, mais je vais bien.", "Tu me fais mourir de rire !",
        "J'ai lu un roman sur un ordinateur ancien.", "Il fait doux ce matin, la mer est calme.")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
