"""
NEAR_MISS sentences of the routing corpus (tests/unit/domains/framework/test_domain_routing_corpus.py).
"""

from __future__ import annotations

# Everyday sentences with a common word of a field: nothing must be offered
NEAR_MISS: list[str] = [
    "scrivi uno script bash che rinomina le foto",                 # bash script (coder)
    "write a Dockerfile for my flask app",                         # Dockerfile (coder)
    "tell me the history of the linux kernel",                     # linux kernel (history / main loop)
    "il servizio clienti del negozio è lento",                     # servizio, lento
    "the service at the restaurant was slow",                      # service, slow
    "my memory is full of good moments",                           # memory full
    "the Formula 1 drivers are on the grid",                       # drivers
    "ho comprato un disco in vinile dei Pink Floyd",               # disco
    "how does a package delivery service work?",                   # package, service
    "il disco rigido di mio padre era da 40 MB",                   # disco
    "ho portato la macchina dal meccanico ieri",                     # macchina, meccanico
    "the car park is full",                                        # car
    "my motorbike is red",                                         # motorbike
    "la revisione del documento è finita",                         # revisione
    "ho preso un bollo per la lettera",                            # bollo
    "the battery of my laptop is dead",                            # battery
    "the tyre company had a great quarter",                        # tyre
    "ho fatto una bella analisi del mercato",                      # analisi (no blood)
    "the lab is closed on Sunday",                                 # lab
    "la pressione delle gomme è bassa",                            # pressione (tyres)
    "under pressure from my boss",                                 # pressure
    "il principio di Archimede",                                   # principio (no attivo)
    "my doctor is on holiday",                                     # doctor
    "la visita al museo è domani",                                 # visita
    "the blood moon was beautiful last night",                     # blood
    "la riunione è stata spostata a giovedì",                     # Stata
    "metti la stella cometa in cima al presepe",                   # cometa
    "I used to play the Asteroids arcade game",                    # asteroids
    "mostrami i dati storici delle vendite del 2023",              # storici
    "il telefono ha vibrato tutta la notte",                       # vibrato
    "questa clausola potrebbe ledere i miei diritti",              # lede
    "apri la linguetta della scatola",                              # linguetta
    "la quotatura in borsa della società è prevista a marzo",      # quotatura
    "il riscaldamento globale preoccupa i giovani",                # riscaldamento
    "fai un buon riscaldamento muscolare prima della corsa",       # riscaldamento
    "this is the north star of our strategy",                      # north star
    "chi è il regista di Titanic?",                                # regista
    "ieri sera ho visto un documentario sugli squali",             # documentario
    "add utm parameters to the newsletter links",                  # utm
    "la mozzarella di bufala è buona",                             # bufala
    "le pagelle di mio figlio sono arrivate",                      # pagelle
    "l'economia rischia di stagnare",                              # stagnare
    "mi serve una gonna midi nera",                                # midi
    "who was Ada Lovelace?",                                       # lovelace
    "the intonation of this sentence is a question",               # intonation
    "cambia l'intonazione delle pareti del soggiorno",             # intonazione
    "la prima pagina del documento è vuota",                       # prima pagina
    "write three headlines for my blog post ideas",                # headlines (no news)
    "the menu of the restaurant was expensive",                    # menu
    "il menu del ristorante era caro",                             # menu
    "is colour blindness inherited?",                              # colour blind
    "la mia BMW Z3 fa rumore",                                     # Z3
    "the economy is the engine of growth",                         # engine
    "mio nonno era un bravo cantante",                             # cantante
    "il gioco degli scacchi è una bella metafora della vita",      # gioco
    "il mercato del sabato vende frutta fresca",                    # mercato
    "il mio cliente di posta non scarica i messaggi",              # cliente
    "the CI pipeline fails on the lint step",                      # pipeline
    "rewrite this HTML markup with semantic tags",                 # markup
    "la campagna di Russia di Napoleone fu un disastro",           # campagna
    "la fattura del dentista è arrivata ieri",                     # fattura
    "the stars were beautiful on our holiday",                     # stars
    "ho comprato un nuovo telefono con una bella fotocamera",      # fotocamera
    "write a python function that reads a csv file",               # coding
    "ricordami di chiamare la mamma domani",                       # reminder
    "translate this email into English",                           # translation
    "che ore sono a New York?",                                    # time
    "summarise this pdf for me",                                   # document
    "the movie was great, who wrote the soundtrack?",              # movie
    "I need to fix the bug in the login page",                     # coding
    "how many calories are in an apple?",                          # food (no plan)
    "la batteria del telefono dura poco",                          # battery
    "set a timer for ten minutes",                                 # timer
    "go.mod is missing a require line",                            # .mod (Go module)
    "send me the meeting notes",                                   # notes
    "il treno è in ritardo di dieci minuti",                       # treno (no strike)
    "unsubscribe me from the newsletter",                          # newsletter (no writing)
    "l'opera di Verdi mi emoziona sempre",                         # opera
    "what's the capital of Australia?",                            # trivia
    "tell me about the history of rome please",                    # framework sentence
    "tra noi due c'è chimica",                                     # chimica
    "we have great chemistry together",                            # chemistry
    "serve un farmaco salvavita",                                  # salvavita
    "mio padre fa il saldatore in un'officina di Pisa",           # saldatore (welder)
    "hai visto il videoclip nuovo di Madame?",                     # videoclip
    "watch the music video of this song with me",                  # music video
    "estrai le note dai dati del verbale",                         # note (annotations) from data
    "the music industry data for 2025 are out",                    # music + data, no sonification
    "I watched a short film yesterday",                            # short film
    "stasera vado in palestra",                                    # palestra
    "send me the brochure of the hotel",                           # brochure
    "I got a flyer in the mail today",                             # flyer
    "ho visto la locandina del concerto",                          # locandina
    "mandami degli stickers divertenti",                           # stickers
    "mia nonna faceva il ricamo a mano",                           # ricamo
    "send me an animated gif of a cat",                            # animated gif
    "the cat is in Julia's room",                                  # in julia
    "the birds are singing outside",                               # singing
    "we rented a houseboat for the holidays",                      # houseboat
    "il buco nero dei conti pubblici cresce",                      # buco nero
    "domani ho un appuntamento dallo psichiatra",                  # psichiatra (a patient)
    "what is the differential diagnosis of chest pain?",           # differential diagnosis
    "il mio ex è un manipolatore",                                 # manipolatore
    "l'esoscheletro degli insetti è fatto di chitina",             # esoscheletro
    "his voice sounded robotic on the phone",                      # robotic
    "sto leggendo un romanzo bellissimo",                          # romanzo
    "il giornalista ha detto che domani piove",                    # giornalista
    "ho compilato il questionario del medico",                     # questionario (to fill in)
    "fill in this questionnaire for the hotel",                    # questionnaire (to fill in)
    "ho preso l'aereo per Londra ieri",                            # aereo
    "my flight to Paris was delayed",                              # flight
    "the patient has a viral infection",                           # medicine
    "il gatto dorme sul divano",                                   # everyday
    "che tempo fa domani a Bologna?",                                # weather stays in the main loop (I155)
    "what is the weather forecast for Florence this weekend?",     # weather stays in the main loop (I155)
    "ho una lezione di yoga domani",                               # lezione
    "la lezione di oggi è stata lunga",                            # lezione
    "a pomodoro sauce recipe",                                     # pomodoro
    "the palace of Versailles",                                    # palace
    "major league baseball",                                       # major
    "a quiz show on TV tonight",                                   # quiz
    "il quiz di ieri sera in TV",                                  # quiz
    "il mio insegnante di guida",                                  # insegnante
    "un corso di cucina vicino a me",                              # corso
    "la rubrica del telefono",                                     # rubrica
    "flash the firmware",                                          # flash
    "studio legale a Milano",                                      # studio
    "la legge di gravità spiega le maree",                         # legge
    "ho firmato il contratto del telefono",                        # contratto
    "the contract of the football player was renewed",             # contract
    "il ricorso alla forza non è mai giustificato",                # ricorso
    "ho fatto la disdetta di Netflix ieri",                        # disdetta
    "the law of large numbers in statistics",                      # law
    "fammi un riassunto del capitolo sul diritto romano",          # diritto (history)
    "the course of the river",                                     # course
    "memory leak in my program",                                   # memory
    "the exam room is on the left",                                # exam
    "my teacher said the essay was good",                          # teacher
    "prune the stale branches of my git repository",              # pruning (agriculture)
    "the garden party is on Saturday",                             # garden
    "ho comprato l'olio d'oliva al supermercato",                  # olio
    "harvest the e-mail addresses from this page",                 # harvest
    "la pianta di Roma con i monumenti",                           # pianta (a map)
    "seed the database with test data",                            # seed
    "abito in Serra San Bruno",                                    # serra
    "find the root cause of the bug",                              # root
    "grape juice for the kids",                                    # grape
    "il mutuo soccorso era un'associazione operaia",              # mutuo (mutual aid)
    "the budget of the film was huge",                             # budget
    "mi serve una marca da bollo per il certificato",              # bollo
    "the tax on sugar was in the news",                            # tax
    "il prezzo forfettario del trasloco è 500 euro",               # forfettario (flat price)
    "the interest of the readers is high",                         # interest
    "le spese di spedizione sono gratuite",                        # spese
    "il tan della funzione",                                       # tan (trigonometry)
    "the journal of the expedition",                               # journal
    "traduci questa frase in inglese",                             # translation (everyday)
    "come si dice gatto in francese?",                             # translation (everyday)
    "what does this German word mean?",                            # translation (everyday)
    "la localizzazione del telefono è attiva",                     # localizzazione (GPS)
    "the translation of the Bible by Luther",                      # translation (history)
    "my memory is not what it used to be",                         # memory
    "il glossario alla fine del libro",                            # glossario
    "the cat is on the table",                                     # cat
    "un testo parallelo alla strada",                              # parallelo
    "the strings of my guitar are old",                            # strings
    "the camera is ready to record",                               # camera ready
    "ho letto un articolo interessante sul giornale",              # articolo
    "write an abstract class in Java",                             # abstract
    "the review of the restaurant was bad",                        # review
    "a paper bag for the groceries",                               # paper
    "il revisore dei conti ha firmato il bilancio",                # revisore
    "my thesis is that the economy will recover",                  # thesis
    "cita la fonte di questa notizia",                             # citation (news)
    "la ricetta della felicità è stare insieme",                   # ricetta
    "il medico mi ha fatto la ricetta per l'antibiotico",          # ricetta (prescription)
    "ho cucinato la pasta ieri sera",                              # cucinare
    "the kitchen sink is leaking",                                 # kitchen
    "la dispensa del corso di diritto è online",                   # dispensa (lecture notes)
    "my diet is going well this month",                            # diet
    "the cook book on the shelf is dusty",                         # cook
    "a jar of coins on the table",                                 # jar
    "the tyre pressure is low",                                    # pressure (canning)
    "the train to Florence leaves at nine",                        # train
    "ho fatto un test set di domande per il colloquio",            # test set
    "my data leaked in a breach, what should I do?",               # leakage (privacy)
    "fine-tune the wording of this email",                         # fine-tune (writing)
    "the seeds of the tomatoes are sprouting",                     # seeds
    "la loss del mio fondo d'investimento",                        # loss
    "set a deadline for the model railway project",                # model
    "the price of bread went up",                                  # price (no comparison)
    "il prezzo della benzina è salito",                            # prezzo
    "ho fatto un bel viaggio",                                     # viaggio
    "we had a great trip",                                         # trip
    "the hotel was nice",                                          # hotel
    "domani vado in vacanza",                                      # vacanza
    "check out this cool video",                                   # check out
    "my wallet is empty",                                          # wallet
    "packing the boxes for the move",                              # packing
    "ci vediamo in stazione",                                      # stazione
    "la sicurezza sul lavoro è importante",                        # sicurezza
    "the security guard was at the door",                          # security
    "il virus dell'influenza gira",                                # virus
    "giornata porte aperte all'università",                        # porte aperte
    "ho dimenticato la password del wifi",                         # password
    "the vulnerability of the elderly in winter",                  # vulnerability
    "fai lo scan di questo documento",                             # scan
    "encryption of the message in a spy novel",                    # encryption
    "ho installato un nuovo router",                               # router
    # the triggers added for the agents' declared examples (audit 2026-10-14)
    "I cooked a pork chop with apples for dinner",                 # pork chop (porkchop plot)
    "l'orologio a pendolo del nonno suona ogni ora",               # pendolo (pendulum period)
    "the front door is stuck again",                               # front door (door camera)
    "the bank's data breach was all over the news",                # data breach (my password)
    "quando dico grazie lo penso davvero",                         # quando dico (implied requests)
    "I need to remember to buy milk",                              # remember (memorise)
    "my fishing reels are tangled",                                # reels (vertical version for Reels)
    "lo scrittore cerca la sua ispirazione nella letteratura russa",   # letteratura (literature search)
    "la manipolazione dei dati in pandas è lenta",                  # manipolazione (argus)
    "data manipulation with numpy arrays",                         # manipulation (argus)
    "frame the photo better before printing",                      # frame (argus framing)
    "write a persuasive cover letter for me",                      # persuasive (argus)
]
