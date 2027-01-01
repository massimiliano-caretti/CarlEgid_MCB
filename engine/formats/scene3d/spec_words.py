"""
The words a small model may write instead of the exact choices of a 3D scene's spec (engine/formats/scene3d/spec.py
validates against these choices and re-exports the tables): English synonyms and the commonest words of the person's
own language (Italian first, then French, Spanish, German for the landscapes). Keys are lower case with spaces as "_".
What the request completion reads from the person's sentence is in landscape_words.py (five languages).
"""

from __future__ import annotations

SETTING_WORDS = {"landscape": "meadow", "countryside": "meadow", "field": "meadow", "park": "meadow",
                 "garden": "meadow", "outdoor": "meadow", "grassland": "meadow", "nature": "meadow",
                 "woods": "forest", "wood": "forest", "woodland": "forest", "jungle": "forest", "trees": "forest",
                 "lakeside": "lake", "lakeshore": "lake", "pond": "lake", "mountain": "mountains", "alps": "mountains",
                 "valley": "mountains", "hill": "hills", "stream": "river", "riverside": "river", "creek": "river",
                 "country_road": "road", "highway": "road", "city": "street", "city_street": "street",
                 "town": "street", "living_room": "room", "kitchen": "room", "bedroom": "room", "interior": "room",
                 "indoor": "room", "indoors": "room", "house": "room", "hall": "room", "sea": "beach",
                 "ocean": "beach", "coast": "beach", "seaside": "beach", "outer_space": "space", "sea_floor": "underwater",
                 "seabed": "underwater", "under_water": "underwater",
                 # the model may answer in the person's language: the commonest Italian words
                 "spiaggia": "beach", "mare": "beach", "prato": "meadow", "campagna": "meadow", "parco": "meadow",
                 "giardino": "meadow", "bosco": "forest", "foresta": "forest", "lago": "lake", "laghetto": "lake",
                 "montagna": "mountains", "montagne": "mountains", "monti": "mountains", "alpi": "mountains",
                 "valle": "mountains", "collina": "hills", "colline": "hills", "fiume": "river", "torrente": "river",
                 "strada": "road", "strada_di_campagna": "road",
                 "città": "street", "citta": "street", "via": "street", "stanza": "room", "sala": "room", "salotto": "room",
                 "soggiorno": "room", "cucina": "room", "camera": "room", "casa": "room", "spazio": "space",
                 "sott'acqua": "underwater", "sottacqua": "underwater", "fondale": "underwater",
                 # French, Spanish, German landscapes
                 "foret": "forest", "bois": "forest", "bosque": "forest", "selva": "forest", "wald": "forest",
                 "lac": "lake", "see": "lake", "montagnes": "mountains", "montana": "mountains",
                 "montanas": "mountains", "berge": "mountains", "gebirge": "mountains", "colinas": "hills",
                 "hugel": "hills", "riviere": "river", "fleuve": "river", "rio": "river", "fluss": "river"}
# words joining two places in one setting ("forest with lake", "bosco e lago")
SETTING_JOINS = frozenset("and with by near among the a of e con tra fra vicino al alla ai alle sul sulla del della "
                          "et avec y con entre und mit am".split())
LIGHT_WORDS = {"day": "sun", "sunny": "sun", "daylight": "sun", "noon": "sun", "afternoon": "sun", "clear": "sun",
               "dawn": "morning", "sunrise": "morning", "dusk": "sunset", "evening": "sunset", "golden_hour": "sunset",
               "cloudy": "overcast", "grey": "overcast", "moonlight": "night", "dark": "night",
               "warm": "sunset", "warm_light": "sunset", "warm_sunlight": "sunset", "soft": "overcast",
               "soft_light": "overcast", "diffuse": "overcast", "calda": "sunset", "morbida": "overcast",
               "window_light": "window", "indoor": "window", "lamplight": "lamp", "candlelight": "lamp",
               "sole": "sun", "giorno": "sun", "mattina": "morning", "alba": "morning", "tramonto": "sunset",
               "sera": "sunset", "nuvoloso": "overcast", "notte": "night", "finestra": "window", "lampada": "lamp"}
RELATION_WORDS = {"inside": "in", "into": "in", "within": "in", "on_top_of": "on", "onto": "on", "upon": "on",
                  "over": "above", "beneath": "under", "below": "under", "underneath": "under", "near": "next_to",
                  "beside": "next_to", "by": "next_to", "next": "next_to", "close_to": "next_to",
                  "in_front": "in_front_of", "front": "in_front_of", "before": "in_front_of", "back": "behind",
                  "around_of": "around", "scatter": "scattered", "everywhere": "scattered", "among": "scattered",
                  "at": "next_to", "dentro": "in", "sopra": "on", "su": "on", "sotto": "under", "accanto": "next_to",
                  "vicino": "next_to", "davanti": "in_front_of", "dietro": "behind", "intorno": "around",
                  "attorno": "around", "sparsi": "scattered", "sparse": "scattered", "sopra_a": "above"}
MOTION_WORDS = {"swimming": "swim", "flying": "fly", "walking": "walk", "running": "run", "driving": "drive",
                "riding": "ride", "orbiting": "orbit", "rotating": "rotate", "spin": "rotate", "spinning": "rotate",
                "turn": "rotate", "turning": "rotate", "float": "bob", "floating": "bob", "bobbing": "bob",
                "swaying": "sway", "falling": "fall", "drop": "fall", "drifting": "drift", "move": "path",
                "moving": "path", "follow_path": "path", "glide": "fly", "hop": "walk", "jump": "bob",
                "still": "none", "static": "none", "idle": "none", "": "none", "nuota": "swim", "nuotare": "swim",
                "vola": "fly", "volare": "fly", "cammina": "walk", "camminare": "walk", "corre": "run",
                "correre": "run", "guida": "drive", "pedala": "ride", "ruota": "rotate", "gira": "rotate",
                "galleggia": "bob", "ondeggia": "sway", "cade": "fall", "fermo": "none", "gallop": "run",
                "galloping": "run", "galoppa": "run", "trot": "run", "trotting": "run"}
# an action of a sequence in the model's words (what the request completion reads is in landscape_words.py)
ACTION_WORDS = {"walking": "walk", "running": "run", "gallop": "run", "galloping": "run", "trot": "run",
                "swimming": "swim", "flying": "fly", "stand": "stop", "standing": "stop", "still": "stop",
                "idle": "stop", "halt": "stop", "rest": "stop", "none": "stop", "eat": "graze", "eating": "graze",
                "grazing": "graze", "graze_grass": "graze", "drinking": "drink", "look_around": "look",
                "looking": "look", "corre": "run", "galoppa": "run", "cammina": "walk", "si_ferma": "stop",
                "fermo": "stop", "pascola": "graze", "bruca": "graze", "mangia": "graze", "beve": "drink",
                "guarda": "look", "sitting": "sit", "sit_down": "sit", "seduto": "sit", "si_siede": "sit",
                "siede": "sit"}
MOVE_WORDS = {"push": "push_in", "push-in": "push_in", "dolly_in": "push_in", "zoom_in": "push_in",
              "zoom": "push_in", "circle": "orbit", "around": "orbit", "track": "follow", "tracking": "follow",
              "fixed": "static", "still": "static", "pan_left": "pan", "pan_right": "pan", "orbita": "orbit",
              "giro": "orbit", "segui": "follow", "fissa": "static", "fisso": "static", "avvicina": "push_in",
              "panoramica": "pan"}


