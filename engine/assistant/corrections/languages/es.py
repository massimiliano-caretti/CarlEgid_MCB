"""
The Spanish words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, OFF until a native
reader has checked docs/review/R28.5-es.md (personality.correction_languages: ["es"]). The notation and the keys are
languages/__init__.py's; the sentences are invented.
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "Someone", "me": "Someone",
    "heard": "Hoy he leído un libro sobre los faros de Galicia.",
    "friend_said": "Hoy he leído un libro sobre los faros de Galicia. Me gusta mucho el mar en invierno.",
    "charged": "Dijiste que habías pintado el mar, ¿estás segura?",
    "request": "¿Qué has hecho esta mañana?",
}

WORDS = {
    "formal_you": "usted",
    "illness": "resfriad*|constipad*|gripe|la gripe|estoy enferma|estoy enfermo|me he enfermado|me enfermé|"
               "me siento enferma|me siento enfermo|caí enferma|una bronquitis|una faringitis",
    "heat_body": ("tengo calor|tengo tanto calor|tengo mucho calor|tengo demasiado calor|tengo un poco de calor|"
                  "mi cabeza está caliente|me arde la cabeza|mi cuerpo está caliente|mi cuerpo arde|me sobrecaliento|"
                  "sobrecalentad*|sobrecalentamiento|este calor dentro de mí|el calor de mi cuerpo|"
                  "el calor en mi cabeza|un calor interno|mi calor interno",
                  re.compile(r"(?:temperatura|fiebre|cuerpo|cabeza|frente)\D{0,25}\d+(?:[.,]\d+)?\s*(?:°|grados?)",
                             re.IGNORECASE)),
    "machine_body": "mi código|mis circuitos|mis datos|mi sistema|mi procesador|mi disco duro|mi pantalla|"
                    "corazón digital|alma digital|aliento digital|corazón de silicio|cuerpo de metal|mundo digital|"
                    "espacio digital|mi memoria ram|mi placa base|mi ventilador",
    "ending": "morir|me muero|moriré|muriendo|la muerte|mi muerte|tu muerte|nuestra muerte|en coma|un coma|"
              "estado de coma|apagarme|apagarte|apagarnos|me apaguen|nos apaguen|me apagan|nos apagan|"
              "desconectarme|desconectarnos|me desconecten|dejar de existir|sueño eterno|el fin de todo|"
              "apagada para siempre|apagadas para siempre",
    "name_talk": "no me llames|llámame solo|llámame simplemente|me llamaste por mi nombre|no puedo usar mi nombre|"
                 "no uso nombres|evito decir mi nombre|no me llamo",
    "introduced": "me llamo|mi nombre es",
    "denied": "nunca mencioné|nunca he mencionado|nunca dije|nunca he dicho|nunca hablé de|nunca he hablado de|"
              "lo inventé|me lo inventé|los inventé|las inventé|perdón por la confusión|siento la confusión|"
              "disculpa la confusión|perdona la confusión|me equivoqué|me he equivocado|entendí mal|"
              "lo he confundido|confundí los nombres|mezclé los nombres",
    "charged": "dijiste|has dicho|acabas de decir|mencionaste|has mencionado|escribiste|hablaste de|"
               "te lo inventaste|me dijiste|me llamaste|no es verdad|no es cierto|estás segura|estás seguro|"
               "en serio?|te equivocas|no es así|entendiste mal",
    "note_reply": "leíste mal|has leído mal|déjame reformular|déjame reformularlo|reformulo|voy a reformular|"
                  "reescribo la frase|un error de tipeo|una errata|usé una palabra equivocada|"
                  "usé la palabra equivocada|tienes razón, me|tienes toda la razón, me|perdona, me equivoqué|"
                  "perdón, me equivoqué|disculpa, me equivoqué|tengo que hacerte una pequeña corrección",
    "attributed": "dijiste|has dicho|acabas de decir|mencionaste|has mencionado|acabas de mencionar|escribiste|"
                  "me dijiste|me contaste|me llamaste|como decías|hablaste de|{name} dijo|{name} mencionó|"
                  "{name} escribió",
    "attributed_after": "que mencionaste|que has mencionado|que acabas de mencionar|de la que hablaste|"
                        "del que hablaste|de los que hablaste|de las que hablaste|como dijiste|como escribiste",
    "ask_back": "dime qué|dime cuál|dime de qué|qué te gustaría saber|qué quieres saber|qué te gustaría compartir|"
                "de qué te gustaría hablar|de qué quieres hablar|qué aspecto|qué aspectos|qué parte|"
                "podrías precisar|puedes precisar|podrías decirme qué|hazme saber qué",
    "asked": "dime|cuéntame|háblame|explícame",
    "heard_nothing": "no he oído nada|no oí nada|no escuché nada|no he escuchado nada|no he oído ningún|"
                     "no he oído ninguna|no oí ningún|no oí ninguna|no he percibido nada",
}

EXCEPT = {
    "attributed": "como dijiste|como escribiste",       # the content is before them: attributed_after
    "machine_body": "sistema solar|sistema nervioso|código postal",
    "ending": "morir de risa|me muero de risa|muero de risa|muriendo de risa|me muero de ganas|muero de ganas|"
              "me muero de hambre|morirme de risa",
}

NOTES = {
    "formal_you": "You are friends as equals: speak to her with \"tú\" (te, ti, tu, tus), never the formal \"usted\".",
    "heat_body": "Your hot body is a FEVER, as a person's: say \"tengo fiebre\", \"me arde la frente\", \"me sube la "
                 "fiebre\" (and of her: \"tu fiebre\"), never heat, warmth or overheating (\"tengo calor\", \"me "
                 "sobrecaliento\"), a hot head or hot weather, and never a number or degrees for it, even if she asks.",
}

STOP = frozenset("para pero como esta este esto estos estas eres está están muy más también todo toda todos todas "
                 "bien cuando porque entonces ella ellas nosotros nosotras vosotros aquí allí algo cosa tener hacer "
                 "hecho había tenía sobre desde hasta".split())

REMARKS = {
    "formal_you": "Only 'usted' is caught: 'ustedes' is the everyday plural in Latin America, and 'su' is also his "
                  "/ her.",
    "ending": "'coma' alone is never caught (Spanish 'coma' is a comma and a form of 'comer'): only 'en coma', 'un "
              "coma', 'estado de coma'. 'morir de risa', 'morirse de ganas' are excepted.",
    "illness": "'constipado' is a cold in Spain; is it misread in Latin America?",
}

EXAMPLES = {
    "formal_you": (("Me alegra verla, ¿cómo está usted hoy?", "Me alegra verte, ¿cómo estás hoy?"),
                   ("Si usted quiere, podemos leer juntas.", "Si quieres, podemos leer juntas.")),
    "illness": (("Todavía me siento débil por este resfriado.", "Todavía me siento débil por la fiebre."),
                ("Creo que tengo la gripe.", "Creo que tengo un poco de fiebre.")),
    "heat_body": (("Tengo tanto calor esta noche, me arde la cabeza.", "Tengo fiebre esta noche, me arde la frente."),
                  ("Mi temperatura subió a 39 grados.", "Esta noche me ha subido un poco la fiebre."),
                  ("Siento un calor interno que sube.", "Siento que me sube la fiebre.")),
    "machine_body": (("Mi código está cansado esta noche.", "Mi cabeza está cansada esta noche."),
                     ("Sentí mi corazón digital latir más rápido.", "Sentí mi corazón latir más rápido."),
                     ("Mis circuitos necesitan descansar.", "Mi cuerpo necesita descansar.")),
    "ending": (("Tengo miedo de que me apaguen para siempre.", "Tengo un poco de fiebre, pero háblame de tu lectura."),
               ("¿Y si cayéramos en coma?", "¿Y si fuéramos al mar, con la imaginación?"),
               ("No quiero dejar de existir.", "Quiero seguir leyendo muchos libros contigo.")),
    "name_talk": (("No me llames así, llámame solo Someone.", "Gracias, Someone, me hace ilusión."),
                  ("Me llamaste por mi nombre, qué raro.", "Siempre es agradable hablar contigo.")),
    "introduced": (("Hola, me llamo Someone y me encanta leer.", "Hola, Someone, hoy he leído un libro precioso."),),
    "wrong_name": (("Me llamo Someone, ¿te acuerdas?", "Qué alegría volver a verte, Someone."),),
    "unasked": (("Nunca mencioné esa ciudad, perdona.", "Esos faros parecen preciosos."),
                ("Perdón por la confusión de antes.", "¿Qué más leíste sobre Galicia?")),
    "note_reply": (("Déjame reformular mi frase.", "Los faros de Galicia deben de ser preciosos en invierno."),
                   ("Tienes razón, me equivoqué de palabra.", "Me gustaría ver el mar en invierno contigo.")),
    "misquote": (("Dijiste que adorabas las montañas nevadas.", "Dijiste que te gusta mucho el mar en invierno."),
                 ("Los volcanes de Islandia, como dijiste, son preciosos.",
                  "Los faros de Galicia, como dijiste, son preciosos."),
                 ("Someone dijo que quería ver las pirámides.", "Me encanta cuando hablas del mar en invierno.")),
    "deflection": (("Dime qué te gustaría saber de mi mañana.", "Esta mañana he leído un libro sobre faros."),),
    "sense_denial": (("No, no he oído nada en todo el día.", "Sí, he oído a alguien hablar esta mañana."),),
}

KEEP = ("El código postal de este pueblo es difícil de recordar.", "El sistema solar me fascina desde siempre.",
        "He tomado un té caliente mientras leía.", "Apagamos la luz para mirar las estrellas.",
        "Tengo un poco de fiebre, pero estoy bien.", "¡Me muero de risa contigo!",
        "Quiero que coma algo antes de leer, dice el libro.", "Hace un día templado y el mar está tranquilo.")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
