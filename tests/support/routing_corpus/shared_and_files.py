"""
SHARED requests and FILES cases of the routing corpus (tests/unit/domains/framework/test_domain_routing_corpus.py).
"""

from __future__ import annotations

# Requests that legitimately belong to two agents (the tie-break lines of both are added to the turn note)
SHARED: list[tuple[str, frozenset[str]]] = [
    # argus reads how a text persuades; an op-ed or a press release is also a writing genre
    ("find the logical fallacies in this op-ed", frozenset({"argus", "writing"})),
    ("do a critical discourse analysis of this press release", frozenset({"argus", "writing"})),
    ("track the training runs with Comet ML", frozenset({"mlresearch"})),          # Comet ML is not a comet
    ("crea un'automazione di Home Assistant che riavvia il router quando il wifi non funziona",
     frozenset({"homeassistant", "sysadmin"})),
    ("quanto costa ricaricare l'auto elettrica con la wallbox e qual è il consumo in kWh/100 km?",
     frozenset({"electrical", "vehicles"})),
    ("calcola la distanza di frenata dell'auto e controlla le pastiglie dei freni", frozenset({"vehicles"})),
    # own medical data vs training: health owns the medical values, fitness the training plan
    ("esporta i dati di apple health e fammi una scheda di allenamento", frozenset({"fitness", "health"})),
    ("an ancient manuscript was found in Bologna: date it", frozenset({"history"})),
    # the trigger cases of the delegation eval (eval/delegation/cases.jsonl) that were missed
    ("Compute the integral of e^(-x^2) over the real line, symbolically", frozenset({"mathematics"})),
    ("Risolvi il sistema di congruenze x≡2 mod 3, x≡3 mod 5, x≡2 mod 7", frozenset({"mathematics"})),
    ("Dove si vede Saturno stasera da Bologna?", frozenset({"astronomy"})),
    ("Che data gregoriana corrisponde al 4 ottobre 1582 giuliano?", frozenset({"history"})),
    ("Distanza e azimut da Bologna al Monte Bianco", frozenset({"geography"})),
    ("Transpose the chords C G Am F up a whole tone", frozenset({"music"})),
    ("she is an integral part of the team", frozenset()),
    ("calcola le mie zone cardiache dai dati del Garmin", frozenset({"fitness", "garmin"})),
    ("aerospace engineering: compare the drag of a rocket fairing and a wing", frozenset({"aeronautics", "astronautics"})),
    ("ingegneria aerospaziale: da dove comincio?", frozenset({"aeronautics", "astronautics"})),
    ("passo dell'elica: come lo scelgo?", frozenset({"aeronautics", "naval"})),
    ("translate my MATLAB script to Julia and check the eigenvalues", frozenset({"julia", "mathematics"})),
    ("da matlab a julia: porta questo solutore", frozenset({"julia", "mathematics"})),
    ("simula in Julia un sistema di ODE e confrontalo con Python", frozenset({"julia", "mathematics"})),
    ("port my MATLAB solver to Julia and compare outputs numerically", frozenset({"julia", "mathematics"})),
    ("cortocircuito sulla scheda: il regolatore di tensione scalda", frozenset({"electrical", "electronics"})),
    ("develop the plywood panels of my stitch-and-glue kayak for the CNC router", frozenset({"fabrication", "naval"})),
    ("metodo degli elementi finiti: spiegami la teoria e fai l'analisi FEM della staffa",
     frozenset({"mathematics", "mechanics"})),
    ("plot the Bode plot of this RC filter in ngspice", frozenset({"electronics", "mathematics"})),
    ("RC circuit: compute the time constant of this RC circuit", frozenset({"physics"})),
    # business: the plan and its figures; the copy belongs to writing, the visuals to graphics
    ("piano di marketing con copywriting per i post", frozenset({"business", "writing"})),
    ("marketing plan with a brand identity and a logo design for the launch", frozenset({"business", "graphics"})),
    # translation: the text itself and its style belong to writing, singable lyrics to music, code ports to julia
    ("proofreading of the translation memory export", frozenset({"translation", "writing"})),
    ("correzione di bozze del file XLIFF tradotto", frozenset({"translation", "writing"})),
    ("traduzione cantabile del testo e il file di localizzazione", frozenset({"music", "translation"})),
    ("translate to julia and update the l10n files", frozenset({"julia", "translation"})),
    # data sonification of a spectrum (2026-10-16 case): the spectrum belongs to chemistry, the melody to music
    ("fai una piccola melodia dai dati FTIR come propone la letteratura", frozenset({"chemistry", "music"})),
    ("make a small melody that sonifies FTIR spectra as the scientific literature proposes",
     frozenset({"chemistry", "music"})),
    ("make a short melody from the FTIR data, the way the literature does it", frozenset({"chemistry", "music"})),
    # food: recipes, meal plans and the food table belong to cooking, training macros and targets to fitness
    ("piano alimentare per il bulking con i macronutrienti", frozenset({"cooking", "fitness"})),
    ("meal plan for my cut with my TDEE", frozenset({"cooking", "fitness"})),
    # a diet for a medical finding: the lab values belong to health, the meal plan to cooking
    ("ho il colesterolo alto nelle analisi del sangue: fammi un piano alimentare", frozenset({"cooking", "health"})),
    ("my blood test shows high cholesterol: make me a meal plan", frozenset({"cooking", "health"})),
    # teaching a subject: the teacher owns the method, the subject agent the content and its computations
    ("preparami un piano di lezione sulla fotosintesi", frozenset({"biology", "teacher"})),
    ("creare un corso di chitarra per principianti", frozenset({"music", "teacher"})),
    ("quiz for my students on volcanoes", frozenset({"geography", "teacher"})),
    ("quiz me on the periodic table", frozenset({"chemistry", "teacher"})),
    ("prepara un piano di lezione sulla relatività ristretta", frozenset({"physics", "teacher"})),
    ("fammi un quiz sulla seconda guerra mondiale", frozenset({"history", "teacher"})),
    ("lesson plan on the Roman empire", frozenset({"history", "teacher"})),
    # agriculture with its neighbours: rasters and weather (geography), devices (Home Assistant), lab biology
    ("calcola l'NDVI del mio vigneto dalle bande Sentinel-2", frozenset({"agriculture", "geography"})),
    ("leggi il sensore di umidità del suolo da Home Assistant", frozenset({"agriculture", "homeassistant"})),
    ("analisi del suolo del mio orto: cosa manca?", frozenset({"agriculture", "biology"})),
    ("plant disease on my tomato leaves: what is it?", frozenset({"agriculture", "biology"})),
    # law and its neighbours: the Legal agent owns the rules, the subject agent its own computations
    ("fammi un quiz sul codice civile", frozenset({"legal", "teacher"})),
    ("ho ricevuto una diffida formale: è una truffa via sms?", frozenset({"legal", "society"})),
    ("contratto di appalto per la ristrutturazione: mi serve anche la CILA?", frozenset({"architecture", "legal"})),
    # the paper's workflow belongs to academic, its prose to writing
    ("proofreading of my research paper before the camera-ready deadline", frozenset({"academic", "writing"})),
    ("correzione di bozze del mio articolo scientifico", frozenset({"academic", "writing"})),
    ("cerca su PubMed gli studi sulla fotosintesi artificiale", frozenset({"academic", "biology"})),
    # experiments and their statistics belong to mlresearch, the paper written from them to academic
    ("build the ablation table of my conference paper from the runs", frozenset({"academic", "mlresearch"})),
    ("scrivi l'articolo scientifico con i risultati della rete neurale su 5 seed",
     frozenset({"academic", "mlresearch"})),
    ("prove by induction the convergence rate of gradient descent", frozenset({"mathematics", "mlresearch"})),
    ("search Semantic Scholar for papers on sheaf neural networks", frozenset({"academic", "mlresearch"})),
    ("build a course on machine learning", frozenset({"mlresearch", "teacher"})),
    ("LoRa radio module range with an ESP32", frozenset({"electronics"})),           # LoRa radio, not LoRA
    # household money: personal finance owns mortgages and personal taxes, mathematics the formula, business the firm
    ("fammi il piano di ammortamento di un mutuo da 150000 euro al 3%", frozenset({"finance", "mathematics"})),
    ("calcola l'IMU della seconda casa A/2 con rendita catastale 800 euro", frozenset({"architecture", "finance"})),
    ("apro la partita iva forfettaria: prepara un preventivo commerciale per il primo cliente",
     frozenset({"business", "finance"})),
    # travel: trips and prices; strikes belong to society, places and maps to geography
    ("c'è uno sciopero dei treni venerdì: organizza un viaggio alternativo per Roma",
     frozenset({"society", "travel"})),
    ("pianifica un viaggio e calcola la distanza geodetica tra Bologna e Vienna", frozenset({"geography", "travel"})),
    ("plan a trip to Iceland and show the earthquakes near Reykjavik on a map", frozenset({"geography", "travel"})),
    ("are my security cameras exposed? check the open ports", frozenset({"cameras", "security"})),
    # one owner per concept: the formula's owner is offered alone, the user's own data add their agent
    ("qual è la mia frequenza cardiaca massima a 45 anni?", frozenset({"fitness"})),
    ("calcola le zone di frequenza cardiaca per un 40enne", frozenset({"fitness"})),
    ("compute my acute chronic workload ratio from my runs", frozenset({"fitness"})),
    ("calcola il carico di allenamento ACWR delle ultime settimane", frozenset({"fitness", "garmin"})),
    ("training load CTL ATL TSB from my Garmin activities", frozenset({"garmin"})),
    ("calcola il mio BMI: 80 kg, 1,80 m", frozenset({"fitness"})),
    ("piano di corsa per la mezza maratona in 12 settimane", frozenset({"fitness"})),
    ("create a marathon training plan and send it to my Garmin watch", frozenset({"fitness", "garmin"})),
    # growth curves: biology; ddCt and differential expression: bioinformatics; chemical speciation: chemistry
    ("fit the bacterial growth curve of my plate reader OD600 data", frozenset({"biology"})),
    ("calcola il ddCt della mia qPCR con GAPDH come riferimento", frozenset({"bioinformatics"})),
    ("differential gene expression from RNA-seq counts with DESeq2", frozenset({"bioinformatics"})),
    ("espressione genica differenziale da conte RNA-seq", frozenset({"bioinformatics"})),
    ("la regolazione dell'espressione genica negli eucarioti", frozenset({"biology"})),
    ("diagramma di speciazione dell'acido fosforico in funzione del pH", frozenset({"chemistry"})),
    ("speciation diagram of carbonic acid", frozenset({"chemistry"})),
    ("come avviene la speciazione allopatrica?", frozenset({"biology"})),
    ("explain allopatric speciation in Darwin's finches", frozenset({"biology"})),
    # tides: astronomy; Kepler, Carnot and the Reynolds number: physics; pipe pressure drops: mechanics
    ("a che ora c'è l'alta marea domani a Livorno?", frozenset({"astronomy"})),
    ("low tide times at Brest tomorrow", frozenset({"astronomy"})),
    ("the high tide of populism", frozenset()),
    ("calcola il periodo orbitale di Giove con la terza legge di Keplero", frozenset({"physics"})),
    ("ciclo di Carnot: rendimento tra 300 K e 600 K", frozenset({"physics"})),
    ("pressure drop in a 50 mm water pipe with Darcy-Weisbach", frozenset({"mechanics"})),
    # geologic eras: geography; on this day: history; the Julian Day of an instant: astronomy
    ("the Jurassic period: when did it start?", frozenset({"geography"})),
    ("I watched Jurassic Park yesterday", frozenset()),
    ("what happened on this day in history", frozenset({"history"})),
    ("calcola il giorno giuliano del 1 gennaio 2000", frozenset({"astronomy"})),
    # cable voltage drops: electrical (no electronics main-loop tool for them)
    ("calcola la caduta di tensione su un cavo da 2.5 mm2 lungo 30 m", frozenset({"electrical"})),
    # the food-composition table: cooking; calorie targets: fitness; the user's medical values: health
    ("valori nutrizionali di 100 g di pasta dalla tabella CREA", frozenset({"cooking"})),
    ("quante proteine ha il petto di pollo secondo CIQUAL?", frozenset({"cooking"})),
    ("food composition table lookup: calories of 150 g of rice", frozenset({"cooking"})),
    ("calcola i macronutrienti del mio fabbisogno per la massa", frozenset({"fitness"})),
    ("la mia glicemia a digiuno è 130: cosa devo mangiare?", frozenset({"health"})),
    # ports and firewall: security; disks, services and logs: sysadmin
    ("quali porte sono aperte sul mio computer?", frozenset({"security"})),
    ("check my firewall rules", frozenset({"security"})),
    ("il disco è pieno: cosa occupa spazio?", frozenset({"sysadmin"})),
    ("why is the service failing to start? check the journal logs", frozenset({"sysadmin"})),
    ("smartctl says my disk has reallocated sectors", frozenset({"sysadmin"})),
    # experiments: mlresearch; the paper: academic
    ("the training loss of my transformer diverges after 3 epochs", frozenset({"mlresearch"})),
    ("compare the seeds of my training runs with a statistical test", frozenset({"mlresearch"})),
    ("write the related work section of my NeurIPS paper", frozenset({"academic"})),
]

# (message, attached files, expected set)
FILES: list[tuple[str, tuple[str, ...], frozenset[str]]] = [
    ("why does this unit fail?", ("nginx.service",), frozenset({"sysadmin"})),
    ("read this", ("System.evtx",), frozenset({"sysadmin"})),
    ("check /etc/fstab for me", (), frozenset({"sysadmin"})),
    ("read this", ("trackLog-2026-Oct-01_10-16-52.csv",), frozenset({"vehicles"})),
    ("read this", ("referto_analisi_2025.pdf",), frozenset({"health"})),
    ("read this", ("results.hl7",), frozenset({"health"})),
    ("importa", ("blood_pressure_omron.csv",), frozenset({"health"})),
    ("open the attachment", ("run_2026-10-01.fit",), frozenset({"garmin"})),
    ("cosa c'è in questo file?", ("albero.ged",), frozenset({"history"})),
    ("check it", ("board.kicad_pcb",), frozenset({"electronics"})),
    ("analizza", ("reads_R1.fastq.gz",), frozenset({"bioinformatics"})),
    ("look", ("model.ifc",), frozenset({"architecture"})),
    ("read this", ("caffeine.sdf",), frozenset({"chemistry", "robotics"})),    # SDF: molecules and Gazebo worlds
    ("read this", ("survey.sav",), frozenset({"analyst"})),
    ("read this", ("score.musicxml",), frozenset({"music"})),
    ("read this", ("track.gpx",), frozenset({"geography"})),
    ("read this", ("aspirin.cif",), frozenset({"chemistry"})),                     # small-molecule CIF
    ("read this", ("1abc.cif",), frozenset({"bioinformatics", "chemistry"})),     # a PDB entry id: mmCIF or CIF
    ("read this", ("AF-P12345-F1-model_v4.cif",), frozenset({"bioinformatics", "chemistry"})),   # AlphaFold model
    ("read this", ("film.fdx",), frozenset({"film"})),
    ("read this", ("part.step",), frozenset({"mechanics"})),
    ("read this", ("benchy.gcode",), frozenset({"fabrication"})),
    ("read this", ("flight.ulg",), frozenset({"aeronautics", "robotics"})),         # PX4 log: flight or autonomy
    ("read this", ("mission.waypoints",), frozenset({"aeronautics", "robotics"})),   # missions: both read them
    ("read this", ("robot.urdf",), frozenset({"robotics"})),
    ("read this", ("plan.dwg",), frozenset({"architecture", "mechanics"})),        # DWG: buildings or parts
    ("read this", ("cloud.laz",), frozenset({"architecture", "geography"})),       # LiDAR: survey or terrain
    ("read this", ("iss.tle",), frozenset({"astronautics", "astronomy"})),         # TLE: orbit or sky passes
    ("read this", ("automations.yaml",), frozenset({"homeassistant"})),
    ("read this", ("logo.psd",), frozenset({"graphics"})),
    ("read this", ("novel.scriv",), frozenset({"writing"})),
    ("read this", ("phq9_responses.csv",), frozenset({"psychology"})),
    ("read this", ("diary_2026-10-01.md",), frozenset({"presence"})),
    ("read this", ("feeds.opml",), frozenset({"society"})),
    ("read this", ("strong.csv",), frozenset({"fitness"})),
    ("read this", ("cells.fcs",), frozenset({"biology"})),
    ("read this", ("sky.fits",), frozenset({"physics"})),
    ("read this", ("hull_offsets.csv",), frozenset({"naval"})),
    ("read this", ("solver.jl",), frozenset({"julia"})),
    ("read this", ("plot.ggb",), frozenset({"mathematics"})),
    ("read this", ("onvif_profile.xml",), frozenset({"cameras"})),
    ("read this", ("quadro.qet",), frozenset({"electrical"})),
    ("read this", ("hip_main.dat",), frozenset({"astronomy"})),
    ("read this", ("rocket.ork",), frozenset({"astronautics"})),
    ("read this", ("vocab.apkg",), frozenset({"teacher"})),
    ("read this", ("ecowitt_2026-09.csv",), frozenset({"agriculture"})),
    ("read this", ("quaderno_di_campagna_2026.xlsx",), frozenset({"agriculture"})),
    ("read this", ("legge_431_1998.akn",), frozenset({"legal"})),
    ("check the signature", ("contratto.pdf.p7m",), frozenset({"legal"})),
    ("open the receipt", ("daticert.xml",), frozenset({"legal"})),
    ("read this", ("conto_2026.ofx",), frozenset({"finance"})),
    ("read this", ("casa.gnucash",), frozenset({"finance"})),
    ("read this", ("spese.beancount",), frozenset({"finance"})),
    ("read this", ("client.tmx",), frozenset({"translation"})),
    ("read this", ("glossary.tbx",), frozenset({"translation"})),
    ("read this", ("manual_de.xlf",), frozenset({"translation"})),
    ("read this", ("it.po",), frozenset({"translation"})),
    ("read this", ("strings.xml",), frozenset({"translation"})),
    ("read this", ("Localizable.xcstrings",), frozenset({"translation"})),
    ("apri project.sdlxliff", (), frozenset({"translation"})),
    ("read this", ("references.bib",), frozenset({"academic"})),
    ("read this", ("main.tex",), frozenset({"academic"})),
    ("read this", ("library.ris",), frozenset({"academic"})),
    ("import storia.gift.txt into Moodle", (), frozenset({"teacher"})),
    ("read this", ("lasagne.cook",), frozenset({"cooking"})),
    ("read this", ("my_recipes.paprikarecipes",), frozenset({"cooking"})),
    ("aggiorna pantry.csv", (), frozenset({"cooking"})),
    ("read this", ("orders_export_1.csv",), frozenset({"business"})),
    ("read this", ("Acme-Campaigns-Oct-1-2026-Oct-31-2026.csv",), frozenset({"business"})),
    ("read this", ("model.safetensors",), frozenset({"mlresearch"})),
    ("read this", ("events.out.tfevents.1728.host",), frozenset({"mlresearch"})),
    ("read this", ("sshd_config",), frozenset({"security"})),
    ("read this", ("home_nmap.xml",), frozenset({"security"})),
    ("read this", ("lynis-report.dat",), frozenset({"security"})),
    ("apri results.sarif", (), frozenset({"security"})),
    ("read this", ("go.mod", "notes.txt", "data.csv", "report.pdf", "photo.jpg"), frozenset()),
    ("apri sky.fits e board.kicad_pcb", (), frozenset({"physics", "electronics"})),     # file names written
    ("four files", ("a.fit", "b.ged", "c.gcode", "d.ifc"), frozenset({"garmin", "history", "fabrication",
                                                                      "architecture"})),
    ("read this", ("ticket.pkpass",), frozenset({"travel"})),
    ("read this", ("gtfs_ataf.zip",), frozenset({"travel"})),
    ("read this", ("boarding_pass_FR123.pdf",), frozenset({"travel"})),
    ("read this", ("conferma_prenotazione.eml",), frozenset({"travel"})),
]

# The agents' declared examples (`examples` in each <name>.md, embedded for the similarity offer) that the
# deterministic routing (no embeddings) offers together with another agent: a legitimate overlap, each agent's
# boundary names the other's part. Every other declared example offers exactly its own agent (audit 2026-10-14).
SHARED_EXAMPLES: dict[str, frozenset[str]] = {
    # literature search and the review matrix (academic) on a machine-learning topic (mlresearch)
    "cerca la letteratura su graph neural networks per la verifica formale e fammi la matrice della revisione":
        frozenset({"academic", "mlresearch"}),
    # the transcript's text (writing) turned into an ELAN annotation (analyst)
    "trasforma la trascrizione dell'intervista in un file ELAN con un tier per parlante":
        frozenset({"analyst", "writing"}),
    # an RC filter (electronics) with a Bode plot (mathematics)
    "RC filter simulation in ngspice with a Bode plot": frozenset({"electronics", "mathematics"}),
    # readiness from the watch data (garmin) and the training decision (fitness)
    "my HRV dropped and I slept 5 hours: should I train hard today?": frozenset({"fitness", "garmin"}),
    "analizza il mio carico di allenamento e le zone cardiache dell'ultimo mese": frozenset({"fitness", "garmin"}),
    # Julia code (julia) for a numerical method (mathematics)
    "simula in Julia un sistema di ODE e confrontalo con il codice Python": frozenset({"julia", "mathematics"}),
    "port my MATLAB solver to Julia, compare outputs numerically and time both": frozenset({"julia", "mathematics"}),
    # a training run (mlresearch) read as data science (analyst, through the playbook topic)
    "train this classifier in the background, log the loss and stop it if it diverges":
        frozenset({"analyst", "mlresearch"}),
    # the hull panels (naval) cut on the CNC router (fabrication)
    "develop the plywood side panels of my stitch-and-glue kayak for the CNC router":
        frozenset({"fabrication", "naval"}),
    # a physical fit (physics) read as data science (analyst, through the playbook topic)
    "fit these measurements with error bars to an exponential decay and tell me if the chi-square is good":
        frozenset({"analyst", "physics"}),
    # an implied request in conversation (presence) about the heating (homeassistant)
    "quando dico 'fa freddo qui' capisci che devi proporre di alzare il riscaldamento?":
        frozenset({"homeassistant", "presence"}),
    # a course or a lesson (teacher) on a subject (music, biology)
    "preparami un corso completo di chitarra per principianti in 8 settimane, con lezioni, video e quiz":
        frozenset({"music", "teacher"}),
    "spiegami la fotosintesi a un ragazzo di 13 anni in modo coinvolgente, con una storia":
        frozenset({"biology", "teacher"}),
}
