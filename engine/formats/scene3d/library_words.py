"""
The words of the 3D scene composer (engine/formats/scene3d/library.py): what a free object name means, which colour a
colour word is, which size word makes a thing bigger or smaller. Multilingual user-input data (English, Italian,
French, Spanish, German), matched on the lower-cased name with the accents removed (library.normalise), as regular
expressions with word boundaries added by the resolver.

    ITEM_WORDS    library key -> one regex of its names (the longest match in a name wins)
    COLOR_WORDS   colour name -> (regex, linear RGB)
    SIZE_WORDS    regex -> scale factor
    STOP_WORDS    articles and prepositions dropped before matching
    RELATION_PHRASES  relation -> regex of the words that say it in a request ("dentro", "sull", "next to")
    WITH_WORDS, ROUND_WORDS   "con", "with"...; "sferico", "round"... (the request completion, completion.py)
    SHAPE_WORDS   shape -> regex ("quadrato", "long", "ovale"): a square, long or oval table is made so (library.py)
    WATER_WORDS   "with water", "pieno d'acqua": a container's water, made (never a detail noted as missing)
    HOLDS_WORDS, INSIDE_WORDS   "X containing Y", "X con dentro Y"; "X with Y inside": a compound name split (tidy.py)
    PART_WORDS    the parts of a thing ("pinne", "tail", "roof"): a colour or material next to one is that part's
    BINDERS, NEUTRAL_WORDS   between a part and its colour ("le", "di"); words that ask for nothing ("con", "a forma")
    PROCEDURAL_WORDS, STATUE_WORDS   "procedurale", "rigged"; "statua", "figurine", "toy": the procedural animal
                  asked by name, or a still likeness of an animal (animals.py)
"""

from __future__ import annotations

# Order matters only for a tie of the same length: put the more specific key first.
ITEM_WORDS: dict[str, str] = {
    # ---- glass and containers
    "fishbowl": (r"fish ?bowl|goldfish bowl|(?:round|spherical|sphere|glass) (?:aquarium|fish ?tank|bowl)|"
                 r"glass sphere|acquari\w* (?:sferic\w*|tond\w*|rotond\w*)|boccia(?: per (?:i )?pesci)?|"
                 r"bocc[ei]a di vetro|vaschetta (?:per (?:i )?pesci|tonda|rotonda)|sfera di vetro|"
                 r"ciotola di vetro|bocal(?: a poissons?)?|pecera(?: redonda)?|goldfischglas|fischglas|glaskugel"),
    "aquarium": r"aquarium|fish ?tank|acquari\w*|vasca (?:per|dei) pesci|pecera|acuario|aquarien",
    "vase": r"vases?|vas[oi]|jarr[oó]n|jarrones|floreros?|vasen?",
    "glass": r"(?:drinking )?glass(?:es)?|bicchier[ei]|verres?|trinkglas|trinkglaser|glaser",
    "bottle": r"bottles?|bottigli[ae]|bouteilles?|botellas?|flaschen?",
    "jar": r"jars?|barattol[oi]|vasett[oi]|bocaux?|tarros?",
    "cup": r"cups?|mugs?|tazz[ae]|tazzin[ae]|tasses?|tazas?|becher|tassen?",
    "bowl": r"bowls?|ciotol[ae]|scodell[ae]|bols?|cuencos?|schalen?|schussel\w*",
    "plate": r"plates?|dish(?:es)?|piatt[oi]|assiettes?|platos?|teller",
    "candle": r"candles?|candel[ae]|bougies?|velas?|kerzen?",
    # ---- furniture
    "table_round": (r"round table|coffee table|tavol\w* (?:rotond\w*|tond\w*)|tavolino|table (?:ronde|basse)|"
                    r"mesa (?:redonda|baja|de centro)|runder tisch|couchtisch"),
    "table": r"tables?|tavol[oi]|tavoli|mesas?|tisch\w*|scrivani[ae]|desks?",
    "chair": r"chairs?|sedi[ae]|sedie|chaises?|sillas?|stuhl|stuhle|stools?|sgabell[oi]",
    "armchair": r"armchairs?|poltron[ae]|fauteuils?|sillon(?:es)?|sessel",
    "sofa": r"sofas?|couch(?:es)?|divan[oi]|canape\w*|sofa",
    "bed": r"beds?|lett[oi]|lits?|camas?|bett(?:en)?",
    "shelf": r"(?:book)?shel(?:f|ves)|bookcases?|librer\w*|scaffal\w*|mensol[ae]|etageres?|estanter\w*|regal\w*",
    "cabinet": r"cabinets?|cupboards?|dressers?|armadi\w*|credenz[ae]|cassettier\w*|commodes?|armarios?|schrank",
    "rug": r"rugs?|carpets?|tappet[oi]|tapis|alfombras?|teppich\w*",
    "lamp_floor": r"floor lamps?|standing lamps?|lampad\w* da terra|piantan\w*|lampadaire|lampara de pie|stehlampe",
    "lamp": r"lamps?|lampad\w*|abat-?jour|lampes?|lamparas?|lampen",
    "tv": r"tv|televisions?|televisor\w*|televisione|fernseher",
    "piano": r"pianos?|pianoforte|klavier",
    "painting": r"paintings?|pictures? on the wall|quadr[oi]|dipint[oi]|tableaux?|cuadros?|gemalde",
    "clock": r"clocks?|orolog\w*|horloges?|relojes?|reloj|uhr|uhren",
    # ---- animals
    "goldfish": r"goldfish|pesc[ei] ross[oi]|pesciolin[oi] ross[oi]|poissons? rouges?|pez dorado|peces dorados|goldfisch\w*",
    "fish": r"fish(?:es)?|pesc[ei]|pesciolin[oi]|poissons?|pez|peces|fische?",
    "shark": r"sharks?|squal[oi]|requins?|tiburon(?:es)?|haifisch\w*",
    "dolphin": r"dolphins?|delfin[oi]|dauphins?|delfines|delfin(?:e)?",
    "whale": r"whales?|balen[ae]|baleines?|ballenas?|wale?",
    "manta_ray": r"manta(?: rays?)?s?|razz[ae] mant[ae]|raies? mantas?|mantarochen?",
    "turtle": r"turtles?|tortoises?|tartarug[ah]e?|tortues?|tortugas?|schildkrote",
    "gull": r"(?:sea)?gulls?|gabbian[oi]|mouettes?|goelands?|gaviotas?|mowen?",
    "bird": r"birds?|uccell[oi]|uccellin[oi]|passer[oi]|oiseaux?|pajar[oi]s?|aves?|vogel|vogeln?|sparrows?|robins?",
    "duck": r"ducks?|anatr[ae]|papere?|canards?|patos?|enten?",
    "butterfly": r"butterfl(?:y|ies)|farfall[ae]|papillons?|mariposas?|schmetterling\w*",
    "cat": r"cats?|kittens?|gatt[oi]|gattin[oi]|micio|chats? tigres?|chats?|gatos?|katzen?|katze",
    "dog": (r"dogs?|pupp(?:y|ies)|pugs?|can[ei]|cagnolin[oi]|cucciol[oi]|carlin[oi]|chiens?|perros?|hunde?|mops|"
            # an animal on four legs and nothing more said: the procedural rig's default body (a dog's)
            r"quadrupeds?|quadruped[ei]|quadrupedes?|cuadrupedos?|four[- ]legged(?: animals?| creatures?)?|"
            r"(?:animal[ei]? )?(?:a )?quattro zampe|vierbeiner\w*"),
    "horse": r"horses?|cavall[oi]|chevaux|cheval|caballos?|pferde?",
    "cow": r"cows?|mucc[ah]e?|vacch[ae]|vaches?|vacas?|kuhe?",
    "sheep": r"sheep|pecor[ae]|moutons?|ovejas?|schafe?",
    "pig": r"pigs?|piglets?|maial[ei]|maialin[oi]|porc[oi]|porcs?|cochons?|cerdos?|schweine?|ferkel",
    "llama": r"llamas?|lama|lamas|alpacas?",
    "zebra": r"zebr[ae]s?|zebre|cebras?",
    "rabbit": r"rabbits?|bunn(?:y|ies)|conigli\w*|lapins?|conejos?|hasen?|kaninchen",
    # ---- four-legged animals of the procedural rig (blender_side/kits/quadruped_species.py): alive, they walk
    "lion": r"lions?|lionesse?s?|leon[ei]|leonessa|leonesse|lionnes?|leon(?:es)?|leona|lowen?|lowin",
    "tiger": r"tigers?|tigress\w*|tigr[ei]|tigresse|tigres|tigerin",
    "leopard": r"leopards?|leopard[oi]|leopardes?|leopardos?|leoparden?",
    "cheetah": r"cheetahs?|ghepard[oi]|guepards?|guepardos?|geparde?n?",
    "puma": r"pumas?|cougars?|mountain lions?|coguar[oi]|couguars?",
    "panther": r"(?:black )?panthers?|panter[ae]|pantere|pantera nera|pantheres?|panteras?|panthern?",
    "jaguar": r"jaguars?|giaguar[oi]|jaguares",
    "lynx": r"lynx(?:es)?|lince|linci|linces|luchse?",
    "wolf": r"wol(?:f|ves)|lup[oia]|lupi|lupe|louve?s?|loups|lobos?|lobas?|wolfe?",
    "fox": r"fox(?:es)?|volp[ei]|renards?|zorr[oa]s?|fuchs|fuchse|fuchsin",
    "coyote": r"coyotes?",
    "jackal": r"jackals?|sciacall[oi]|chacals?|chacales|schakale?",
    "hyena": r"hyenas?|ien[ae]|hyenes?|hienas?|hyanen?",
    "bear": r"bears?|ors[oa]|orsi|orse|orsett[oi]|ours|ourses?|oursons?|osos?|osas?|baren|barin",
    "polar_bear": (r"polar bears?|ors[oi] (?:polar[ei]|bianc[oh]i?)|ours (?:polaires?|blancs?)|osos? polar(?:es)?|"
                   r"eisbar\w*"),
    "panda": r"(?:giant )?pandas?",
    "deer": r"deers?|stags?|fawns?|cerv[oi]|cerbiatt[oi]|dain[oi]|cerfs?|biches?|faons?|ciervos?|venados?|hirsche?|"
            r"rehe?|rehkitz",
    "reindeer": r"reindeers?|caribous?|renn[ae]|rennes|renos?|rentier\w*",
    "moose": r"moose|elks?|alc[ei]|elans?|alces|elche?",
    "antelope": r"antelopes?|antilop[ei]|antilopes?|antilopen?|gazell[ae]s?|gazelle|gacelas?|impalas?",
    "goat": r"goats?|capr[ae]|caprett[oi]|chevres?|chevreaux?|cabras?|ziegen?|ibex(?:es)?|stambecc[oi]|chamois|"
            r"camosci?o?|steinbock\w*|gamsen?",
    "donkey": r"donkeys?|mules?|asin[oi]|asinell[oi]|mul[oi]|anes?|anesse|burros?|asnos?|mulas?|esel\w*|maultier\w*",
    "bison": r"bisons?|buffal(?:o|oes)|bufal[oi]|bisonte|bisonti|buffles?|bisontes|bufalos?|wisente?|buffel\w*|"
             r"yaks?|ox|oxen|bu[eo]i|bue",
    "boar": r"(?:wild )?boars?|cinghial[ei]|sangliers?|jabal[ie]e?s?|wildschwein\w*",
    "camel": r"camels?|dromedar(?:y|ies)|cammell[oi]|dromedari[oi]?|chameaux?|chameau|dromadaires?|camell[oa]s?|"
             r"dromedarios?|kamele?|dromedare?",
    "giraffe": r"giraff[ea]s?|giraffe|giraffen|jirafas?|girafes?",
    "hare": r"hares?|lepr[ei]|lievres?|liebres?|feldhasen?",
    "mouse": r"mouse|mice|top[oi]|topolin[oi]|souris|raton(?:es)?|mause?|maus",
    "rat": r"rats?|ratt[oi]|ratas?|ratten?|ratte",
    "hamster": r"hamsters?|cricet[oi]",
    "squirrel": r"squirrels?|scoiattol[oi]|ecureuils?|ardillas?|eichhornchen|eichhorn\w*",
    "hedgehog": r"hedgehogs?|porcospin[oi]|herissons?|erizos?|igel",
    "raccoon": r"rac+oons?|procion[ei]|ratons? laveurs?|mapaches?|waschbaren?",
    "badger": r"badgers?|tass[oi]|blaireaux?|blaireau|tejon(?:es)?|dachse?",
    "otter": r"otters?|lontr[ae]|loutres?|nutrias?|otter[n]?",
    "ferret": r"ferrets?|weasels?|minks?|stoats?|furett[oi]|donnol[ae]|ermellin[oi]|vison[ei]|furets?|belettes?|"
              r"hurones?|comadrejas?|frettchen|wiesel\w*|nerze?",
    "beaver": r"beavers?|castor[oi]|castors?|castores|biber\w*",
    "guinea_pig": r"guinea pigs?|cavi[ae]|porcellin[oi] d india|cochons? d inde|cobayas?|cobay[oe]s?|meerschweinchen",
    "capybara": r"capybaras?|capibar[ae]|cabiais|carpinchos?|wasserschwein\w*",
    "elephant": r"elephants?|elefant[ei]|elefantes?|elefanten?",
    "rhino": r"rhino(?:s|ceros(?:es)?)?|rinoceront[ei]|rhinoceros|nashorn\w*",
    "hippo": r"hippo(?:s|potamus(?:es)?)?|ippopotam[oi]|hippopotames?|hipopotamos?|nilpferde?|flusspferde?",
    "pony": r"pon(?:y|ies)|poneys?|ponis?|ponys?",
    # ---- people (faceless mannequins; anonymous runners and cyclists are the actors kit's)
    "runner": r"runners?|joggers?|marathoner\w*|maratonet\w*|corridor[ei]|podist\w*|coureurs?|corredor(?:es)?|laufer",
    "cyclist": r"cyclists?|bikers?|ciclist\w*|cyclistes?|ciclistas?|radfahrer\w*",
    "walker": r"walkers?|passers?-?by|pedestrians?|passant[ei]|pedon[ei]|escursionist\w*|pietons?|peatones?|fussganger",
    "mannequin": (r"mannequins?|manichin[oi]|persons?|people|man|men|woman|women|child|children|boy|girl|uom[oi]|"
                  r"donn[ae]|bambin[oi]|ragazz[oi]|ragazz[ae]|personn?es?|hommes?|femmes?|enfants?|personas?|"
                  r"hombres?|mujer(?:es)?|ninos?|menschen?|mann|frau(?:en)?|kind(?:er)?"),
    # ---- nature
    "pine": r"pines?|fir(?: trees?)?|conifers?|christmas trees?|pin[oi]|abet[ei]|sapins?|pinos?|tann\w*|kiefer\w*",
    "palm": r"palms?(?: trees?)?|palm[ae]|palmiers?|palmeras?|palmen?",
    "tree": r"trees?|alber[oi]|arbres?|arbol(?:es)?|baume?|oaks?|quercia|querce",
    "bush": r"bush(?:es)?|shrubs?|hedges?|cespugli\w*|siep[ei]|arbustes?|buissons?|arbustos?|busche?|strauch\w*",
    "plant": (r"(?:potted |house)?plants?|piant[ae]|piantin[ae]|vas[oi] di fiori|plantes?|plantas?|pflanzen?|"
              r"cactus|cact[ie]"),
    "flower": r"flowers?|fior[ei]|fiorellin[oi]|ros[ae]|roses?|tulip\w*|daisy|daisies|margherit\w*|fleurs?|flor(?:es)?|blumen?",
    "rock": r"rocks?|stones?|boulders?|pebbles?|sass[oi]|rocc(?:e|ia)|pietr[ae]|mass[oi]|rochers?|pierres?|rocas?|piedras?|steine?|felsen?|asteroids?|asteroid[ei]",
    "grass": r"grass tufts?|tufts?|ciuff\w* d'erba|erba alta|tall grass",
    "mushroom": r"mushrooms?|fung(?:o|hi)|champignons?|setas?|pilze?",
    "cloud": r"clouds?|nuvol[ae]|nuages?|nubes?|wolken?",
    # ---- buildings and vehicles
    "house": r"houses?|homes?|cottages?|cas[ae]|casett[ae]|villett[ae]|maisons?|casas?|hauser|haus",
    "tower": r"towers?|torr[ei]|tours?|torres?|turme?|skyscrapers?|grattaciel\w*|palazz[oi]|buildings?|edifici\w*",
    "fence": r"fences?|recinz\w*|staccionat\w*|cloture|valla|zaun",
    "streetlight": r"street ?lights?|lampion\w*|lampioni|street ?lamps?|lampadaires? de rue|farolas?|strassenlaterne\w*",
    "bench": r"bench(?:es)?|panchin[ae]|panch[ei]|bancs?|bancos?|banke?",
    "car": r"cars?|automobil\w*|auto|macchin[ae]|voitures?|coches?|autos?|wagen|sports? car",
    "truck": r"trucks?|lorr(?:y|ies)|camion\w*|furgon\w*|vans?|lkw",
    "bus": r"bus(?:es)?|autobus|pullman|autobuses",
    "bicycle": r"bicycles?|bikes?|biciclett\w*|bici|velos?|bicicletas?|fahrrad\w*",
    "boat": r"boats?|sailboats?|barc[ah]e?|barchett[ae]|bateaux?|barcos?|boote?|yachts?|ships?|navi|nave",
    "plane": r"(?:air)?planes?|aircraft|aere\w*|aviones?|avions?|flugzeug\w*",
    "hot_air_balloon": (r"hot[- ]air balloons?|mongolfier\w*|montgolfieres?|globos? aerostaticos?|"
                        r"heissluftballon\w*"),
    "balloon": r"balloons?|palloncin\w*|ballons? de baudruche|globos?|luftballon\w*",
    "rocket": r"rockets?|razz[oi]|spaceships?|astronav\w*|navicell\w*|fusees?|cohetes?|raketen?",
    # ---- space
    "planet": r"planets?|pianet[ai]|planetes?|planetas?|planeten?|jupiter|saturn\w*|giove|mars|marte",
    "moon": r"moons?|luna|lune|mond",
    "star": r"suns?|stars?|sole|stell[ae]|soleil|etoiles?|sol|estrellas?|sonne|sterne?",
    # ---- things
    "ball": r"balls?|footballs?|soccer balls?|pall[ae]|palloni?|ballons? de foot|pelotas?|balle|balle?",
    "box": r"box(?:es)?|crates?|cubes?|scatol[ae]|cass[ae]|cub[oi]|boites?|cajas?|kisten?|wurfel|kartons?",
    "book": r"books?|libr[oi]|livres?|libros?|bucher|buch",
    "apple": r"apples?|mel[ae]|pommes?|manzanas?|apfel",
    "fruit": r"fruits?|frutt[ae]|frutti|oranges?|aranc[ei]|lemons?|limon[ei]|frutas?|obst",
    "sphere": r"spheres?|sfer[ae]|orbs?|globes?|esferas?|kugeln?",
    "cylinder": r"cylinders?|cilindr[oi]|cylindres?|cilindros?|zylinder|columns?|colonn[ae]|pillars?|pilastr[oi]",
    "cone": r"cones?|con[oi]|kegel|cono",
    "pyramid": r"pyramids?|piramid[ei]|pyramides?|piramides?|pyramiden?",
    "torus": r"torus|tori|donuts?|ciambell[ae]|anell[oi]|rings?|anneaux?",
}

# colour -> (regex of its words, linear RGB used as Base Color)
COLOR_WORDS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "red": (r"red|ross[oaie]|rouges?|roj[oa]s?|rot\w*", (0.62, 0.035, 0.03)),
    "orange": (r"orange|arancion[ei]|arancio|naranjas?|orangen?", (0.85, 0.22, 0.02)),
    "yellow": (r"yellow|giall[oaie]|jaunes?|amarill[oa]s?|gelb\w*", (0.85, 0.62, 0.04)),
    "gold": (r"gold(?:en\w*)?|dorat[oaie]|d'oro|oro|dore\w*|dorad[oa]s?", (0.80, 0.52, 0.12)),
    "green": (r"green|verd[ei]|verts?|vertes?|grun\w*", (0.06, 0.35, 0.06)),
    "blue": (r"blue|blu|azzurr[oaie]|celest[ei]|bleus?|bleues?|azul(?:es)?|blau\w*", (0.04, 0.14, 0.62)),
    "purple": (r"purple|violet|viola|porpora|violett\w*|morad[oa]s?|lila", (0.25, 0.06, 0.45)),
    "pink": (r"pink|ros[ae]|rosa|roses?|rosad[oa]s?", (0.85, 0.32, 0.45)),
    "brown": (r"brown|marron[ei]?|marro[nm]|castan[oaie]|brun\w*|braun\w*", (0.18, 0.08, 0.03)),
    "black": (r"black|ner[oaie]|noir\w*|negr[oa]s?|schwarz\w*", (0.012, 0.012, 0.014)),
    "white": (r"white|bianc[oaie]|bianchi|blanc\w*|blanc[oa]s?|weiss\w*", (0.82, 0.82, 0.80)),
    "grey": (r"gr[ae]y|grigi[oaie]?|gris\w*|grau\w*", (0.22, 0.22, 0.23)),
    "silver": (r"silver|argent\w*|plata|silber\w*", (0.72, 0.72, 0.74)),
    "beige": (r"beige|cream|crema|panna|avorio|ivory", (0.62, 0.50, 0.34)),
}

# material words found in a name ("glass vase", "vaso di vetro") or given as the material
MATERIAL_WORDS: dict[str, str] = {
    "glass": r"glass|vetro|di vetro|cristal\w*|verre|vidrio|glas",
    "wood": r"wood(?:en)?|legno|di legno|bois|madera|holz\w*",
    "metal": r"metal\w*|steel|iron|chrome|acciaio|ferro|metallo|metallic[oa]|metal|acier|fer|hierro|stahl|eisen",
    "plastic": r"plastic|plastica|di plastica|plastique|plastico|kunststoff",
    "fabric": r"fabric|cloth|velvet|leather|stoffa|tessuto|velluto|pelle|tissu|tela|cuero|stoff|leder",
    "ceramic": r"ceramic\w*|porcelain|terracotta|porcellana|ceramica|ceramique|porcelaine|keramik|porzellan",
    "stone": r"stone|marble|granite|pietra|marmo|granito|pierre|marbre|piedra|marmol|stein|marmor",
    "emissive": r"glowing|neon|luminous|luminos\w*|fluorescent\w*|incandescent\w*|brillant\w*|leuchtend\w*",
    "rubber": r"rubber|gomma|caoutchouc|goma|gummi",
    "paper": r"paper|cardboard|carta|cartone|papier|carton|papel|karton|pappe",
}

SIZE_WORDS: dict[str, float] = {
    r"tiny|minuscol\w*|piccolissim\w*|minuscule|diminut\w*|winzig\w*": 0.45,
    r"small|little|piccol\w*|petit\w*|pequen\w*|klein\w*": 0.7,
    r"big|large|grand[ei]|grosso|grossa|gros|grosse|grande|grandes|gross\w*": 1.4,
    r"huge|giant|enorm\w*|gigant\w*|immens\w*|riesig\w*": 2.2,
}

STOP_WORDS = frozenset("""
the a an of with some one two three il lo la i gli le un uno una di del della dello dei degli delle con qualche
le la les un une des du de avec en el los las unos unas con der die das ein eine einen mit aus
""".split())

# Where one thing is relative to another, as a request says it (completion.py reads the request with them). Italian
# articulated prepositions are written out ("sull acquario" after normalise); ambiguous short words that are rarely
# a place (German "um", "an") are left out on purpose.
_IT_ART = r"(?: (?:a|al|allo|alla|all|ai|agli|alle|il|lo|la|l|i|gli|le|un|uno|una|di|del|della|dello))?"
RELATION_PHRASES: dict[str, str] = {
    "in_front_of": (rf"in front of|davanti{_IT_ART}|di fronte{_IT_ART}|devant|en face d\w*|delante d\w*|"
                    r"enfrente d\w*|vor(?: dem| der| den)?"),
    "next_to": (rf"next to|beside|near|close to|by|accanto{_IT_ART}|vicino{_IT_ART}|a fianco d\w*|di fianco"
                rf"{_IT_ART}|a cote d\w*|pres d\w*|junto a\w*|al lado d\w*|cerca d\w*|neben(?: dem| der| den)?"),
    "behind": rf"behind|dietro{_IT_ART}|derriere|detras d\w*|hinter(?: dem| der| den)?",
    "around": (rf"around|intorno{_IT_ART}|attorno{_IT_ART}|autour d\w*|alrededor d\w*|"
               r"rund um(?: den| die| das)?"),
    "above": r"above|over|al di sopra d\w*|au dessus d\w*|por encima d\w*|uber(?: dem| der| den)?",
    "under": rf"under(?:neath)?|beneath|below|sotto{_IT_ART}|sous|debajo d\w*|bajo|unter(?: dem| der| den)?",
    "on": (rf"on top of|on|onto|upon|atop|su|sul|sullo|sulla|sull|sui|sugli|sulle|sopra{_IT_ART}|sur|sobre|"
           r"encima d\w*|auf(?: dem| der| den)?"),
    "in": (rf"inside(?: of)?|into|within|in|dentro{_IT_ART}|nel|nello|nella|nell|nei|negli|nelle|dans|"
           r"a l interieur d\w*|en|im|in(?: dem| der| den)|innerhalb"),
}
# "a bowl with a fish": the second thing is in or on the first
WITH_WORDS = r"with|con|avec|mit|containing|contenente|che contiene|qui contient|que contiene"
# a round or spherical aquarium is the fishbowl; a round table is the round one
ROUND_WORDS = (r"round|spherical|sphere|circular|sferic\w*|sfera|tond\w*|rotond\w*|circolar\w*|rond\w*|"
               r"spherique\w*|circulaire\w*|redond\w*|esferic\w*|circular\w*|rund\w*|kugel\w*")

# Parts of a thing: "pinne blu", "blue fins", "coda bianca" colour a part, never the whole (library.resolve notes
# that part colours are not made yet); a part named alone ("con due code") is a detail the library does not make.
PART_WORDS = (
    r"fins?|tails?|wings?|legs?|paws?|feet|foot|heads?|eyes?|ears?|nose|beak|mane|horns?|spots?|stripes?|scales|"
    r"belly|back|roof|door|doors|windows?|wheels?|handles?|lid|shade|leaves|leaf|petals?|trunk|branch(?:es)?|"
    r"seat|cushions?|frame|top|base|stem|"
    r"pinn[ae]|cod[ae]|ali|ala|zamp[ae]|gamb[ae]|piedi|piede|test[ae]|occhi|occhio|orecchi[ae]?|naso|becco|"
    r"criniera|corn[ao]|macchi[ae]|macchioline|strisce|righe|squame|pancia|schiena|tett[oi]|port[ae]|finestr[ae]|"
    r"ruot[ae]|manic[oi]|coperchio|paralume|fogli[ae]|petal[oi]|tronc[oi]|ram[oi]|sedile|cuscin[oi]|cornice|"
    r"stelo|"
    r"nageoires?|queues?|ailes?|pattes?|tetes?|yeux|oeil|oreilles?|bec|criniere|cornes?|taches?|rayures?|toits?|"
    r"portes?|fenetres?|roues?|feuilles?|petales?|"
    r"aletas?|colas?|alas|patas|cabezas?|ojos?|orejas?|pico|crin|cuernos?|manchas?|rayas?|techos?|puertas?|"
    r"ventanas?|ruedas?|hojas?|petalos?|"
    r"flossen?|schwanz\w*|flugel|beine?|pfoten?|kopfe?|augen?|ohren?|schnabel|mahne|horner|flecken|streifen|"
    r"dach|dacher|turen?|fenster|rader|rad|blatter|bluten\w*")
# the only words that may stand between a part and its colour or material ("le pinne blu", "gambe di metallo")
BINDERS = frozenset("""the il lo la i gli le l les los las el der die das den dem di del della of de du en in aus
colore color colour couleur farbe""".split())
# the name asks for the procedural animal (five languages), even where an installed model exists
PROCEDURAL_WORDS = (r"procedural\w*|procedurale|procedurali|proceduraux|procedimental\w*|prozedural\w*|"
                    r"rigged|riggat[oaie]|con rig|with (?:a )?rig")
# the name asks for a still likeness, not a living animal
STATUE_WORDS = (r"statues?|statuett\w*|statu[ae]|statuin[ae]|sculptures?|sculpted|scultur\w*|scolpit\w*|"
                r"estatuas?|esculturas?|skulptur\w*|figurines?|figurin[ae]|figuras?|figur(?:en)?|"
                r"toys?|giocattol\w*|jouets?|juguetes?|spielzeug\w*|peluche|plush\w*|stofftier\w*|"
                r"ornaments?|soprammobil\w*|bibelots?|monuments?|monumento")
# words of an object's name that ask for nothing the library could miss: connectors, a few verbs of being and
# moving (the motion field says how it moves), shape fillers, the commonest "nice" adjectives
NEUTRAL_WORDS = (
    r"con|with|avec|mit|and|e|ed|et|y|und|or|o|ou|oder|che|that|which|who|qui|que|der|die|das|"
    r"in|a|al|alla|alle|ai|agli|au|aux|zu|zum|zur|da|dal|per|for|pour|para|fur|is|are|sta|stanno|est|esta|ist|"
    r"[a-z]|"
    r"forma|shape|shaped|form|like|come|tipo|style|stile|colore|colou?r|couleur|farbe|"
    r"swimming|swims?|nuota|nuotano|nuotare|flying|flies|vola|volano|walking|walks|cammina|camminano|running|runs|"
    r"corre|corrono|nage|nagent|nada|nadan|schwimmt|schwimmen|"
    r"beautiful|nice|cute|pretty|bello|bella|bel|belle|belli|carin[oaie]|grazios[oaie]|joli\w*|bonit[oa]s?|"
    r"schon\w*|realistic\w*|realistic[oaie]|3d|"
    # realism (five languages): never a missing detail, fidelity.py reports it as a gap the model may offer to fill
    r"realist\w*|photoreal\w*|fotoreal\w*|fotorrealist\w*|hyperreal\w*|iperrealist\w*|lifelike|lebensecht\w*|"
    # the procedural (rigged) animal or a still likeness of it: animals.py reads them, the builder makes them
    + PROCEDURAL_WORDS + "|" + STATUE_WORDS)

# shape adjectives other than round (ROUND_WORDS): a square, long or oval table, rug or box is made in that shape,
# and an installed model stands in only if its name or tags say the same shape (assets.SHAPE_TAGS)
SHAPE_WORDS: dict[str, str] = {
    "square": r"square|quadrat[oaie]|quadrato|carre\w*|cuadrad\w*|quadratisch\w*",
    "long": (r"long|lung[oaie]|lunghi|longue?s?|alargad\w*|lang\w*|rectangular|rettangolar\w*|rectangulaire\w*|"
             r"rechteckig\w*"),
    "oval": r"ovals?|oval[ei]|ovale?s?|ovalad\w*",
}
# water in a container ("with water", "full of water", "pieno d'acqua", "rempli d'eau", "lleno de agua", "mit Wasser")
WATER_WORDS = r"water|acqua|eau|agua|wasser"
FULL_WORDS = r"full|filled|fill|pien[oaie]|riempit[oaie]|colm[oaie]|plein\w*|rempli\w*|llen[oa]s?|voll|gefullt\w*"
# a compound name of a container and what it holds: "a bowl containing a goldfish", "una boccia con dentro un pesce"
HOLDS_WORDS = (r"containing|that contains?|which contains?|holding|that holds?|which holds?|with inside|filled with|"
               r"con dentro|con all interno|contenente|che contiene|che contengono|contenant|qui contient|avec dedans|"
               r"que contiene|conteniendo|con dentro|enthaltend|der enthalt|die enthalt|das enthalt|mit darin")
# "a bowl with a goldfish inside / in it": the words after the held thing
INSIDE_WORDS = r"inside|in it|within|dentro|all interno|dedans|a l interieur|adentro|darin|drin|innen"
# the person asks for high quality (completion.honour_quality): only then a model's quality "high" (1920x1080, 64
# Cycles samples, minutes a frame of a slow render) is kept; normalised text (no accents, ß as ss)
HIGH_QUALITY_WORDS = (
    r"high(?:est)? quality|high res(?:olution)?|top quality|best (?:possible )?quality|max(?:imum)? quality|"
    r"quality (?:high|max(?:imum)?|best)|4k|uhd|ultra hd|full hd|1080p?|2160p?|cinematic|film quality|"
    r"alta qualita|altissima qualita|massima qualita|qualita (?:alta|altissima|massima|migliore|cinema\w*)|"
    r"migliore qualita|miglior qualita|alta definizione|alta risoluzione|cinematografic\w*|"
    r"haute qualite|qualite (?:maximale|maximum|optimale|cinema)|meilleure qualite|haute definition|"
    r"haute resolution|cinematographique\w*|"
    r"alta calidad|maxima calidad|calidad (?:maxima|alta|cine)|mejor calidad|alta definicion|alta resolucion|"
    r"cinematografic\w*|"
    r"hohe[rn]? qualitat|hochste[rn]? qualitat|beste[rn]? qualitat|maximale[rn]? qualitat|hochauflosend\w*|"
    r"kinoqualitat|filmqualitat|kinoreif\w*")
