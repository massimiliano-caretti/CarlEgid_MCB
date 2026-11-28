# Proposta per valutare e completare CarlEgid

**Stato — proposta da valutare.** Il perimetro è il confronto del 27 novembre 2026 fra CarlEgid G:001.0608, Unsloth Studio e libreria, LlamaFactory e Open WebUI.

L’obiettivo proposto è rendere CarlEgid la scelta migliore fra i prodotti confrontati per chi usa un assistente locale e vuole migliorare i propri modelli sullo stesso computer. Sulla RTX 3070 Laptop da 8 GB le priorità sono qualità del lavoro consegnato, ripresa dopo un’interruzione e uso della GPU mentre si continua a chattare. Team, distribuzione desktop e più GPU sono estensioni da valutare negli ambienti a cui si rivolgono. [Matrice delle 76 funzionalità](2026-11-27-confronto-CarlEgid.xlsx) · [TODO di progetto](../../TODO_LIST.md)

| Priorità | Proposta |
|---|---|
| **P1 · Colmare i divari diretti** | Aggiungere le due API standard e valutare lo sblocco di grafici, DPO e training visivo. |
| **P2 · Estendere la copertura** | Ampliare metodi, modelli, formati e piattaforme. |
| **P3 · Servire team e più macchine** | Valutare identità aziendale, archivi condivisi, repliche, multi-GPU e accesso fuori LAN. |
| **Ultima fase · Test, collaudi e benchmark** | **Da chiedere prima.** Ogni prova richiede l’approvazione del proprietario prima di essere eseguita. |

## P1 · API, addestramento e compatibilità dei modelli

| ID | Proposta da valutare e implementare |
|---|---|
| **07 · API standard di fine-tuning** | Esporre /v1/fine_tuning/jobs tramite la coda esistente. Coprire file d’ingresso, creazione, elenco, stato, eventi, checkpoint e annullamento. Definire eventuali estensioni per pausa e ripresa. |
| **08 · API standard video** | Esporre /v1/videos sopra Media Studio con creazione, stato, recupero del risultato e operazioni previste dal contratto scelto. |
| **09 · Grafici live** | Dopo decisione su UNS-2 e SI10, aggiungere loss, eval loss, learning rate e norma del gradiente. Integrare temperatura, VRAM, tempo per step ed ETA quando disponibili. Riusare gli eventi del supervisore e i log. |
| **10 · DPO dalle correzioni** | Dopo decisione su UNS-8, costruire coppie di risposte preferite e scartate con provenienza e controllo qualità. Predisporre una configurazione DPO compatibile con 8 GB. |
| **11 · Training visione-linguaggio** | Dopo decisione su I213 G, partire con SFT su una famiglia VLM e dati immagine/testo. Tenere il DPO multimodale come estensione successiva, subordinata al risultato SFT. |
| **18 · Modelli e kernel** | Pubblicare una matrice di compatibilità per famiglia, contesto, modalità e backend. Esplicitare il fallback e valutare GeGLU, compilazione e ulteriori ottimizzazioni dove il profilo mostra margine. |

[Contratto API corrente](../openapi.json) · [Funzioni opzionali](../OFF_FEATURES.md) · [Stato UNS](../../TODO_LIST.md)

## P2 · Metodi, formati e piattaforme

| ID | Proposta da valutare e implementare |
|---|---|
| **19 · GRPO** | Dopo decisione su UNS-8 e alle condizioni previste da I213 G, predisporre GRPO per un compito con ricompensa verificabile. Separare i dati usati dalle regole di ricompensa dai casi riservati alla valutazione. |
| **20 · Pretraining continuato** | Aggiungere un percorso di pretraining continuato su testo grezzo con deduplicazione, tracciabilità e split separati. |
| **21 · Altri metodi di allineamento** | Valutare separatamente reward modeling, PPO, ORPO e KTO. Selezionare i metodi in base a dati disponibili e limite osservato di SFT o DPO. |
| **22 · Full e freeze fine-tuning** | Aggiungere la selezione dei pesi addestrabili, il piano memoria e checkpoint completi per LLM, su hardware adatto. |
| **23 · Precisioni e formati** | Valutare training FP8, altri schemi QLoRA ed export FP8, INT8 o NVFP4 dove architettura, runtime e hardware li supportano. |
| **24 · Diffusione e altre voci** | Valutare training diffusion per immagini e video e fine-tuning TTS oltre Piper. Trattare l’inferenza text diffusion come voce separata. |
| **25 · Import e rilevamento modelli** | Valutare il rilevamento di cache Hugging Face, LM Studio e ModelScope e il caricamento diretto di safetensors. Includere il percorso MLX già previsto su Apple Silicon. |
| **26 · Hugging Face** | Valutare separatamente il token di lettura per modelli gated e la pubblicazione di adapter, modelli e dataset da export o ricette. Mostrare file, licenza, visibilità e destinazione prima del trasferimento. |
| **27 · Installer e compatibilità hardware** | Completare la distribuzione con Docker, Homebrew e winget. Per il pubblico valutare un installer desktop autonomo e dichiarare separatamente il supporto di inferenza e training per NVIDIA, AMD ROCm, Intel SYCL/Vulkan o XPU, Metal/MLX e CPU. UNS-29 e UNS-D5. |
| **28 · UX e client esterni** | Valutare riordino oltre i preferiti, copertura linguistica e sincronizzazione selettiva delle impostazioni. Valutare accesso Codex con abbonamento tramite un flusso ufficialmente supportato quando richiesto. |
| **29 · Runtime, pesi e isolamento** | Valutare aggiornamento assistito di llama.cpp e rimozione dei pesi da UI tramite cestino. Estendere l’isolamento a macOS dove il percorso è supportabile. UNS-D3, D4 e D5. |

[Decisioni UNS in attesa](../../TODO_LIST.md) · [Installazione e acceleratori](../INSTALL.md)

## P3 · Squadre e più macchine

| ID | Proposta da valutare e implementare |
|---|---|
| **30 · Identità e permessi** | Valutare OIDC/SSO, gruppi e permessi per modelli, raccolte e strumenti. Aggiungere LDAP e SCIM se il target usa una directory aziendale. |
| **31 · RAG condiviso e collaborazione** | Valutare backend vettoriali sostituibili come pgvector se cresce il volume, oltre a testo integrale, reranking e motori di estrazione. Valutare note, spazi e canali di squadra dove artefatti e connettori esistenti coprono il flusso solo in parte. |
| **32 · Monitoraggio per team** | Valutare metriche per account o gruppo, quote, tracciamento dei costi e una classifica Elo nell’Arena quando il volume dei voti la rende utile. |
| **33 · Worker e repliche applicative** | Coordinare stream, permessi pendenti, code, automazioni e storage. Partire da più worker sullo stesso host. Subordinare le repliche su più host a una necessità di carico documentata. |
| **34 · Training distribuito e inferenza multi-GPU** | Valutare DDP su un host, poi FSDP o DeepSpeed. Trattare multi-nodo, tensor parallel per inferenza e job GPU concorrenti come scenari distinti. |
| **35 · Accesso fuori LAN** | Valutare un accesso remoto esplicito solo se cambia il perimetro scelto dal proprietario. Prevedere TLS, gestione delle sessioni e revoca. |

[Architettura per più worker](../SCALE_OUT.md) · [Repliche in Open WebUI](https://docs.openwebui.com/getting-started/advanced-topics/scaling/) · [Training distribuito in LlamaFactory](https://llamafactory.readthedocs.io/en/latest/)

## Decisioni che sbloccano il lavoro

| Decisione | Proposta di valutazione |
|---|---|
| **Grafici live, preferenze e visione** | Decidere separatamente su grafici, DPO e SFT visivo. I grafici servono a chi addestra spesso. Il DPO si valuta dopo la baseline SFT e la visione quando c’è un dataset immagine/testo utile. |
| **Compatibilità esterna** | Scegliere un client reale per ciascuna API, fine-tuning e video, e fissare il sottoinsieme di contratto da garantire. |
| **Hardware e pubblico di riferimento** | Tenere come prima destinazione una postazione locale da 8 GB. Scegliere quali hardware, installazioni e dimensioni dei team dichiarare supportati per gli ambienti di destinazione. |
| **Pubblicazione, credenziali e accesso remoto** | Valutare separatamente token di lettura, scrittura su Hugging Face e accesso fuori LAN. Ciascuna scelta ha un caso d’uso e un perimetro di accesso propri. |

## Passaggio dalla proposta al TODO

Per ogni voce approvata registrare beneficio atteso, dipendenze, piattaforma e risultato atteso. Collegare la proposta alla voce esistente del TODO oppure inserirla nel registro unico. Per le voci sospese resta necessaria la decisione del proprietario. Conservare l’accesso ai dati, le code, le funzionalità esistenti e le impostazioni precedenti durante l’implementazione.

## Copertura della matrice competitiva

I numeri a sinistra sono le righe del foglio **Matrice**. Gli ID rimandano alle proposte di implementazione o alle voci della sezione finale.

| Righe Excel | Voci della proposta |
|---|---|
| 5–14 · Desktop, distribuzione, acceleratori, modelli e CLI | 01, 06, 14, 25, 27, 28 |
| 15–22 · SFT, kernel, training, ricette, import, YAML e iperparametri | 01, 02, 05, 13, 18 |
| 23–33 · Full tuning, CPT, DPO, GRPO, allineamento, VLM, TTS, embedding, diffusione, multi-GPU, precisioni | 10–12, 19–24, 34 |
| 34–41 · Grafici, log, supervisore, export, pubblicazione, API training, coda, valutazione | 01, 02, 05–07, 09, 13, 26, 34 |
| 42–51 · Chat, export conversazioni, UI, lingua, template, Arena, memoria, persone e skill | 02, 04, 06, 14–16, 28 |
| 52–60 · RAG, archivio vettoriale, ricerca, browser, agenti, coding, artefatti, OCR e steering | 03, 04, 15, 31. Lo steering è già opzionale e segue il criterio di valutazione prima dell’attivazione. |
| 61–68 · Galleria, media, voce, calendario, canali, domotica e documenti | 04, 06, 16, 17 |
| 69–80 · API, MCP, monitor, identità, repliche, rete, sandbox, backup, misure, file modello e API video | 05–08, 14, 17, 26, 29–35 |

## Ultima fase · Test, collaudi e benchmark da chiedere prima

Per ciascuna voce, chiedere il via libera al proprietario prima di eseguirla, anche per prove brevi e misurazioni di partenza. Indicare lo scopo, l’ambiente, la durata stimata e l’eventuale uso di GPU, dati, account o servizi esterni. Se una misura è propedeutica a una decisione tecnica, chiedere il via libera anche per quella misura.

### Prove trasversali e collaudi delle funzioni già sviluppate

| ID | Prova | Criterio di completamento | Stato |
|---|---|---|---|
| **01 · Ciclo di fine-tuning** | Eseguire da browser e CLI import, mapping, split, piano VRAM, SFT, stop, ripresa, selezione checkpoint, export GGUF con imatrix e ricaricamento in Ollama o llama.cpp. Correggere gli errori riscontrati sui servizi esistenti. | L’adapter riparte dal checkpoint atteso, tokenizer e template si conservano, la chat mantiene la precedenza e il modello base torna selezionabile. UNS-1, 6, 7 e 18. | **Da chiedere prima** |
| **02 · Adozione degli adapter** | Valutare l’adapter contro il modello base su un set congelato senza sovrapposizioni con addestramento e validazione. Usare l’Arena cieca e i test già previsti. Salvare adapter, configurazione, esiti e condizioni insieme. | L’adapter è promuovibile solo quando passa il criterio fissato prima della prova. Il ritorno al modello precedente è verificato. I213 E4. | **Da chiedere prima** |
| **03 · Qualità sui documenti** | Confrontare CarlEgid e Open WebUI con lo stesso modello, gli stessi documenti e le stesse domande. Includere PDF scansionati, tabelle, fonti in conflitto, file aggiornati e quesiti senza risposta nel materiale. | Sono registrate accuratezza, precisione delle citazioni, recupero dei passaggi pertinenti, astensioni corrette e latenza. Gli errori di ricerca sono distinguibili dagli errori di risposta. T9. | **Da chiedere prima** |
| **04 · Qualità dell’assistente** | Misurare modifiche di codice sottoposte a verifica, ricerche con fonti, creazione e riapertura di artefatti, recupero di fatti e separazione della memoria degli interlocutori. Riusare i piani del progetto e confrontare gli strumenti sullo stesso compito dove possibile. | Sono misurati compiti riusciti, correzioni manuali, tempo alla consegna ed errori dopo ripresa. Sono verificati anche documenti prodotti, notebook e automazioni ricorrenti. | **Da chiedere prima** |
| **05 · Prestazioni del training** | Ripetere il confronto con Unsloth su più sessioni alternate e un secondo modello. Includere LlamaFactory nelle configurazioni comparabili. Registrare versioni, temperatura, clock e condizioni di partenza. | Sono disponibili tempo totale, token/s, VRAM, RAM, energia, errori di memoria e qualità finale. Si possono distinguere i vantaggi replicati dalla variabilità della macchina. TRK-1. | **Da chiedere prima** |
| **06 · Stabilità e ripristino** | Collaudare aggiornamento da dati esistenti, backup, ripristino, perdita della connessione e riavvio durante lavori in coda. Verificare i percorsi normali di UI, CLI e API. | Chat, allegati, memoria, artefatti e checkpoint si riaprono correttamente. I job ripartono oppure segnalano lo stato e il recupero disponibile. | **Da chiedere prima** |
| **12 · Embedding e voce Piper** | Collaudare l’encoder locale e il worker voce con registrazioni autorizzate, dal dataset al checkpoint fino all’adozione esplicita. | Per l’encoder sono misurati Recall@k, MRR e nDCG. Per la voce si valuta l’intelligibilità su frasi nuove e si prova l’export. UNS-28. | **Da chiedere prima** |
| **13 · Training, ricette e log** | Provare ricette sintetiche, cache, ripresa, provenienza per riga, mapping, split, anteprima token, YAML e ricerca di iperparametri con budget. Aprire i log reali TensorBoard e W&B offline. | Il dataset sintetico si reimporta e genera un piano valido. Log, ripresa e risposte a dipendenze mancanti sono verificati. UNS-5 e 10. | **Da chiedere prima** |
| **14 · Hub e runtime** | Provare ricerca e download con consenso, checksum, ripresa, scheda dei fine-tuned, stima VRAM, proiettore per GGUF visivo, controlli llama.cpp, template Ollama, top-k e conservazione del ragionamento. Verificare i provider remoti quando abilitati. | È verificato quale modello viene servito, quali parametri si applicano e come ripristinare la configurazione. Valutare i default per famiglia con A/B. UNS-9, 13, 17 e 27. | **Da chiedere prima** |
| **15 · Arena, ricerca e agenti** | Fare un duello reale con metriche e voto cieco. Collaudare mappa degli specialisti, messaggi, stop e attività in background. Provare piano Deep Research modificabile, filtri dei domini e presa e restituzione del controllo del browser. | Arena verificata anche con caricamento sequenziale. La ricerca segue il piano rivisto e supera una prova con dominio escluso. Il controllo del browser torna correttamente all’agente. UNS-6, 14 e 26, AGM-1. | **Da chiedere prima** |
| **16 · Media, galleria e interfaccia** | Provare immagini e video, dettatura, TTS, voci da campione, musica, separazione, traduzione, galleria, dizionario della pronuncia e wake word. Collaudare editor skill, palette, riordino dei preferiti, accessibilità e onboarding. | I percorsi funzionano con modelli reali su desktop e schermo piccolo. Sono verificati accessi agli allegati, pronuncia, ripristino di una skill e navigazione da tastiera. UNS-11, 12, 15, 19, 20 e 24. | **Da chiedere prima** |
| **17 · MCP e amministrazione locale** | Provare un client MCP HTTP indipendente, le API /v1 esistenti e il monitor. Verificare inviti LAN, QR, scansione dei modelli, consenso per codice di terzi, cache e cestino. | Sono verificati errori e tempi al primo token, revoca degli inviti, isolamento con un secondo account e ripristino di un file. UNS-21, 22, 23 e 25. | **Da chiedere prima** |

### Prove di accettazione per le implementazioni proposte

I riferimenti riprendono gli ID delle implementazioni. Ogni prova si applica alle voci approvate.

| Riferimento | Prova di accettazione | Stato |
|---|---|---|
| **07 · API standard di fine-tuning** | Un client compatibile completa un job. Sono verificate autorizzazioni, ritentativi, riavvio e coerenza fra UI e API. | **Da chiedere prima** |
| **08 · API standard video** | Un client compatibile genera e scarica un video. Accessi fra account, errori, coda GPU e annullamento, se esposto, sono verificati. | **Da chiedere prima** |
| **09 · Grafici live** | Curve e log coincidono, la riconnessione riprende la sessione e l’impatto sul training resta entro la soglia concordata. | **Da chiedere prima** |
| **10 · DPO dalle correzioni** | Il confronto con base e SFT su dati esclusi dimostra il beneficio, con misure su accuratezza, risposte infondate e regressioni generali. | **Da chiedere prima** |
| **11 · Training visione-linguaggio** | Preprocessing, previsione VRAM, stop, ripresa, export e inferenza sono verificati. La qualità è misurata su immagini nuove e la regressione testuale è controllata. | **Da chiedere prima** |
| **18 · Modelli e kernel** | Confrontare precisione numerica, VRAM e velocità con il backend di riferimento per GeGLU, compilazione e altre ottimizzazioni candidate. Distinguere caricamento, addestramento e accelerazione verificata. | **Da chiedere prima** |
| **19 · GRPO** | Sono misurati successo su casi nuovi, costo dei rollout e comportamenti che aggirano il punteggio. | **Da chiedere prima** |
| **20 · Pretraining continuato** | Confrontare con SFT su un dominio scelto. Il risultato migliora nel dominio entro il limite di regressione concordato sui compiti generali. | **Da chiedere prima** |
| **21 · Altri metodi di allineamento** | Per ciascun metodo approvato esistono configurazione riproducibile e miglioramento misurato rispetto al metodo di partenza. | **Da chiedere prima** |
| **22 · Full e freeze fine-tuning** | Qualità e costo sono confrontati con LoRA sullo stesso modello. Stop, ripresa ed export sono verificati. | **Da chiedere prima** |
| **23 · Precisioni e formati** | Per ogni combinazione si conoscono qualità, memoria, acceleratore e runtime. Il modello esportato si ricarica. | **Da chiedere prima** |
| **24 · Diffusione e altre voci** | Dataset, qualità su prompt nuovi, ricaricamento del checkpoint e costo GPU sono verificati per ciascun modello supportato. | **Da chiedere prima** |
| **25 · Import e rilevamento modelli** | Provare rilevamento, duplicati, formati e stima memoria, compreso MLX su Apple Silicon. Ogni combinazione dichiarata si carica nel backend corrispondente. | **Da chiedere prima** |
| **26 · Hugging Face** | Il proprietario controlla esattamente cosa entra ed esce. Un trasferimento interrotto può essere ripreso e l’esito è tracciabile. UNS-D1. | **Da chiedere prima** |
| **27 · Installer e compatibilità hardware** | Provare Docker, winget, Homebrew e i percorsi NVIDIA, AMD, Intel, Apple e CPU dichiarati. Installazione da zero, aggiornamento, ripristino e separazione dei dati sono verificati per piattaforma. UNS-29 e UNS-D5. | **Da chiedere prima** |
| **28 · UX e client esterni** | Percorsi PC–telefono e conflitti di configurazione sono provati. I cataloghi approvati coprono i flussi principali e l’integrazione usa le credenziali previste. | **Da chiedere prima** |
| **29 · Runtime, pesi e isolamento** | Verificare origine, spazio, compatibilità, ripristino di runtime e pesi e isolamento sulle piattaforme dichiarate, compreso macOS se approvato. UNS-D3, D4 e D5. | **Da chiedere prima** |
| **30 · Identità e permessi** | Provisioning, revoca, isolamento e ruolo locale del proprietario sono verificati. | **Da chiedere prima** |
| **31 · RAG condiviso e collaborazione** | Confrontare testo integrale, reranking e motori di estrazione sui casi della voce 03. Verificare migrazione, accessi e ripristino. Registrare il guadagno su qualità, latenza o volume gestito. | **Da chiedere prima** |
| **32 · Monitoraggio per team** | I numeri coincidono con gli eventi reali e rispettano i ruoli. I risultati di valutazione mostrano quante osservazioni li sostengono. | **Da chiedere prima** |
| **33 · Worker e repliche applicative** | La perdita di un worker è recuperabile. Le automazioni partono una volta sola, i limiti valgono globalmente e il guadagno al carico previsto è misurato. | **Da chiedere prima** |
| **34 · Training distribuito e inferenza multi-GPU** | Tempo e costo a parità di qualità sono confrontati con una GPU. Checkpoint, ripresa e priorità della chat sono verificati. UNS-D5. | **Da chiedere prima** |
| **35 · Accesso fuori LAN** | L’accesso fuori LAN è disattivato all’installazione. Quando attivo, accesso e revoca sono verificati dal dispositivo remoto. UNS-D2. | **Da chiedere prima** |

Per ogni prova approvata fissare in anticipo metriche e soglie pertinenti. Conservare modello, hardware, versioni, configurazione, risultati e limiti, inclusi gli esiti inconcludenti. Per i confronti prima e dopo, considerare la variabilità della macchina e il costo dei miglioramenti.

[Set di valutazione congelato](../../scripts/training/frozen_holdout.py) · [Arena](../MODEL_ARENA.md) · [Piani di valutazione](../../eval/plans/README.md) · [Riproducibilità](../../eval/REPRODUCE.md) · [Benchmark di partenza](2026-11-25-finetuning-backends-measured.md) · [Registro delle affermazioni](../CLAIMS.md)
