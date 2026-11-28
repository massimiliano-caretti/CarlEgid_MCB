# Unsloth Studio gaps: urgent TODO block (owner, 2026-11-24)

## What the owner asked, word for word

> "passa tutto questo lavoro da mettere dentro la todo list tra le cose urgenti fallo mettere dentro dalla sessione di carlegid nb msi voglio che si ricorda tutto quanto e lo voglio migliorato in qualità ed in prestazioni, non voglio perdere niente mai regredire e cerca in modo ossessivo le prestazioni fallo mettere in todo list con queste considerazioni"

In English: put all of this work into TODO_LIST.md among the **urgent** items. CarlEgid_MCB does it. Every gap is to be remembered, and built **better than Unsloth Studio in both quality and performance**. Nothing is ever lost, nothing ever regresses, and performance is pursued obsessively.

The source is a comparison made on 2026-11-24 against the official Unsloth Studio docs (v0.1.923-beta, 2026-11-23). The comparison is in the next section. A read-only audit of the CarlEgid code, with the evidence for every row (files, settings, TODO ids), follows at the end of this file.

## Rules that apply to every UNS item (write them once, at the head of the block)

1. **Nothing lost.**
   - Every gap below gets an item, including the low-value ones and the ones that conflict with standing rules; those become ❓ items for the owner.
   - Every existing feature, chat tool, control, icon and switch stays (never-hide-controls).
   - The chat tools `finetune_run`, `finetune_read` and `scripts/training/train_lora.py` stay; the new pages are built on top of them.
2. **Never regress.**
   - Before each piece, write down its baseline: page load time, turn latency, TTFT, tokens per second, VRAM and RAM peaks, training step time, and the prompt tokens of the tool schemas.
   - After the piece, measure the same things again.
   - Any regression blocks the merge.
   - New behaviour that changes the replies or the persons ships OFF, and is switched ON only after an A/B (real-functions-from-theory).
3. **Performance is pursued obsessively.**
   - Measure first, then optimise.
   - Stay hardware-agnostic: adaptive policies, nothing tuned only for the RTX 3070 8 GB.
   - A page loads lazily, so no cost until it is opened.
   - Live charts stream over SSE or WebSocket with throttled updates, not polling.
   - No new tool schema is added to chat turns unless it is needed: tool schemas are expensive (context truncation).
   - Training keeps the existing supervisor: thermal, energy and time caps, and it yields to chat.
4. **Better than Unsloth, not a copy.** Our own names, wording, structure and layout (original-not-copied). Each item says how it beats the Unsloth version.
5. **Standing rules still hold.**
   - Offline at run time.
   - No model or dataset download without the owner's explicit OK.
   - Nothing deleted without consent: Trash, restore points.
   - Only the owner is admin.
   - Code in English; the UI in 9 languages.
   - Small modular files.
   - CarlEgid_MCB bumps the version.
   - Merge and deploy each green piece; restart only when idle.
   - Tests last.
6. **Holds stay holds.** The items already on hold (🚫 SI10 live training charts, 🚫 I213 G vision/DPO/GRPO training) are listed in this block with their 🚫 and cross-referenced, but they are NOT unblocked. "Tutto" might mean the owner lifts them; that question is asked of him separately.

## Items, in priority order (the top 10 first)

| Item | What to build | Comparison rows |
|---|---|---|
| UNS-1 | **Training page**, with sections for Model, Dataset, Parameters, Config and Run. It drives the existing `finetune_run` / `lora_worker` and adds start, stop, resume and a queue. | 28, 37 |
| UNS-2 | **Live training charts**: loss, eval loss, LR, grad norm, GPU temperature, VRAM, step time and ETA, streamed and throttled. | 35 (🚫 SI10: the item is kept, linked, still on hold) |
| UNS-3 | **Dataset import**: local PDF, DOCX, JSON, JSONL, CSV and Parquet, plus the formats alpaca, chatml and sharegpt. Adds column mapping, train/eval split, row range and a token-length preview. Conversion happens once and is cached. | 31, 32 |
| UNS-4 | **Every hyperparameter**: LR, alpha, dropout, target modules, DoRA, RS-LoRA, LoftQ, scheduler, optimizer, warmup and gradient accumulation. The VRAM planner checks each choice before the run and suggests a fit. The config saves to and loads from YAML. | 33, 34 |
| UNS-5 | **Synthetic data builder** (our own design for what Unsloth calls "Data Recipes"). Blocks: seed data, LLM text, LLM JSON, LLM code, LLM judge, templating, Python / SQL / JS validators, samplers and MCP. The flow is validate → preview → full run → training-ready dataset. It also feeds the correction judge for the persons (casebook + synthetic errors). | 42, 43 |
| UNS-6 | **Two-model Arena**: the same prompt to two models side by side, with TTFT, tokens per second, VRAM and a vote. On small GPUs it loads the models one after the other, using residency and the scheduler. | 20 |
| UNS-7 | **Export**: a checkpoint picker, a list-checkpoints command and imatrix GGUF (I213 E1). | 44, 45 |
| UNS-8 | **DPO** from wrong/correct sentence pairs, then GRPO and continued pre-training. | 38 (🚫 I213 G: kept, linked, still on hold) |
| UNS-9 | **Model and dataset Hub page**: search Hugging Face, estimate VRAM, choose the quantisation and show a "Fine-tuned" tab. A download needs the owner's OK per file. | 10, 15 |
| UNS-10 | **TensorBoard and W&B offline logging** during training. | 36 |
| UNS-11 | **Audio, Translate and Video pages** over the existing chat tools. Audio covers speak, clone, music, transcribe, edit, separate and convert. | 11, 12 |
| UNS-12 | **Library page**: one gallery for chats, images, video and files. | 9 |
| UNS-13 | **Chat**: a preserve-reasoning toggle; top-k in the panel; an editable base system prompt and chat template; per-family parameter defaults (built OFF, then A/B); and a model panel that shows quantisation and fine-tuned models. | 15, 19, 21 |
| UNS-14 | **Deep Research**: the owner can edit the plan before it runs and set allowed or blocked sites. | 18 |
| UNS-15 | **Skills editor**. Today skills can be viewed, exported and deleted, but not edited. | 22 |
| UNS-16 | **Chat export** to HTML, PDF and JSONL, besides Markdown and JSON. | 23 |
| UNS-17 | **llama.cpp switches in the UI**: mmap, mlock, RAM cache, checkpoints and vision on/off, in place of hand-written `extra_args`. | 25 |
| UNS-18 | **CLI**: `carlegid train`, `carlegid export` and `carlegid list-checkpoints`; `carlegid run <model>`, which only downloads with consent; `carlegid start <agent>`, which launches Claude Code, OpenCode, pi and others on the local endpoint. | 4, 5, 6 |
| UNS-19 | **Command palette** (Ctrl+P), drag-to-reorder chats, and more UI languages (the owner chooses which). | 8, 13, 14 |
| UNS-20 | **Onboarding and appearance**: a theme and wallpaper step; themes, fonts, contrast and wallpapers; search in the settings. | 3, 53 |
| UNS-21 | **/v1 endpoints**: completions, embeddings, images and audio; an API monitor for requests, TTFT and errors. | 47, 48 |
| UNS-22 | **Invite codes and a LAN QR code** for new users. Only the owner is ever admin. | 49 |
| UNS-23 | **Model file scan** for Hugging Face downloads, and owner approval of `trust_remote_code`. | 51 |
| UNS-24 | **Pronunciation dictionary** for the voice. | 52 |
| UNS-25 | **Cache cleanup page** (with consent, through the Trash), and the MCP server over local HTTP. | 54 |
| UNS-26 | **Browser pane** inside the chat. | 24 |
| UNS-27 | **Direct loading** of safetensors and MLX; Anthropic / OpenRouter connections from the panel, OFF by default. | 17, 27 |
| UNS-28 | **More training types**: vision (🚫 I213 G), audio/TTS voices and embeddings. | 29, 39 |
| UNS-29 | **More installs**: Homebrew, winget and Docker installs; AMD / Intel / Mac paths beyond Ollama. | 7 |

## Owner decisions (❓, go in the decisions part, not the urgent one)

| Item | Why the owner decides |
|---|---|
| UNS-D1 | A Hugging Face token and publishing to Hugging Face: it is an external service. |
| UNS-D2 | An HTTPS tunnel: it is against CarlEgid's no-Internet-access design. |
| UNS-D3 | An "update llama.cpp" button: CarlEgid never downloads on its own. |
| UNS-D4 | Deleting model files from the UI: the never-delete rule applies, so only through the Trash and with consent. |
| UNS-D5 | Low value on this machine: a packaged native app, MLX / ROCm / XPU, a macOS sandbox, multi-GPU / FSDP / tensor parallel, FP8 / NVFP4, full fine-tuning (impractical on 8 GB), ModelScope / LM Studio discovery, text-diffusion models, Codex subscription sign-in. |
| UNS-D6 | Whether "tutto urgente" lifts the holds on SI10 and I213 G. |

## The comparison as shown to the owner (54 rows)

Legend: ❌ missing · 🟡 partly there · 🚫 = already in TODO_LIST but on hold

### 1. Avvio e applicazione
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 1 | App desktop nativa | 🟡 | Ha un lanciatore e una PWA, non un'app impacchettata |
| 2 | Avvio con opzioni (porta, rete locale, tunnel HTTPS) | 🟡 | Porte e rete locale solo da impostazioni; niente tunnel (di proposito: l'accesso da Internet è bloccato) |
| 3 | Procedura di benvenuto (nome, tema, sfondo) | 🟡 | Solo la guida ai modelli e la creazione della persona |
| 4 | Comandi da terminale train / export / list-checkpoints | 🟡 | Ci sono come script, non come comandi `carlegid` |
| 5 | `run modello:QUANT` (scarica e avvia) | ❌ | — |
| 6 | `start <agente>` (avvia Claude Code, OpenCode, pi e altri sul modello locale) | 🟡 | Mostra le configurazioni da copiare, non avvia niente |
| 7 | Installazione da brew / winget / docker; Mac MLX, AMD, Intel | 🟡 | Solo script; AMD e Mac solo tramite Ollama |

### 2. Navigazione
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 8 | Chat: riordino trascinando | 🟡 | Ricerca, fissa, archivia ed elimina ci sono; il trascinamento no |
| 9 | Pagina Library (tutte le chat, immagini, video, file) | 🟡 | Ci sono archivio e Artefatti, manca una galleria unica dei media |
| 10 | Pagina Hub (cerca e scarica modelli e dataset da Hugging Face, stima della memoria) | 🟡 | Solo un catalogo con i comandi da copiare; nessuna ricerca su Hugging Face, niente dataset |
| 11 | Pagine Audio: Parla, Clona, Musica, Trascrivi, Modifica, Separa, Converti | 🟡 | Le funzioni ci sono tutte, **ma solo dalla chat**, non come pagine |
| 12 | Pagine Traduzione e Video | 🟡 | Come sopra: solo dalla chat |
| 13 | Tavolozza dei comandi (Ctrl+P) | 🟡 | Ci sono il menu "/" e Ctrl+K, manca una tavolozza delle azioni |
| 14 | Circa 24 lingue dell'interfaccia | 🟡 | 9 lingue |

### 3. Chat
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 15 | Scelta del modello: ricerca su HF, scheda "Fine-tuned", scelta della quantizzazione, eliminazione dei file | 🟡 | Mancano la ricerca su HF, la scheda dei modelli addestrati, la scelta della quantizzazione e l'eliminazione dal pannello |
| 16 | Trova da solo i modelli di HF e LM Studio; ModelScope | ❌ | Vede solo i GGUF nella cartella dei modelli |
| 17 | Carica safetensors, MLX, modelli di diffusione testuale | 🟡 | GGUF e LoRA GGUF sì; safetensors solo nel modulo di steering (spento) |
| 18 | Deep Research con piano modificabile e siti consentiti o bloccati | 🟡 | Il rapporto con le citazioni c'è; non puoi rivedere il piano né scegliere i siti |
| 19 | Parametri automatici: top-k, prompt di sistema e template modificabili | 🟡 | Mancano top-k nel pannello, la modifica del prompt di base e del template; i parametri per famiglia di modello sono spenti |
| 20 | **Model Arena: due modelli fianco a fianco** | ❌ | L'Arena di CarlEgid confronta N tentativi dello stesso modello |
| 21 | Opzione "Conserva il ragionamento" | ❌ | — |
| 22 | Editor delle Skills | 🟡 | Le Skills si vedono, esportano ed eliminano, non si modificano |
| 23 | Esporta la chat in HTML / PDF / JSONL | ✅ | UNS-16: HTML in un solo file offline (file incorporati fino ai limiti, codice evidenziato, etichette "Nome.Cognome:", nessuna risorsa esterna), JSONL un messaggio per riga che l'importatore di UNS-3 legge come un esempio per chat, PDF della pagina stampata offline (o impaginato con LaTeX), oltre a Markdown e JSON; versioni precedenti delle risposte solo a richiesta; chat temporanea solo come download del browser |
| 24 | Browser dentro la chat | 🟡 | La navigazione automatica c'è, il riquadro nella chat no |
| 25 | Interruttori per llama.cpp (mmap, mlock, cache RAM, checkpoint, visione) | 🟡 | Solo con `extra_args` scritti a mano; la visione non si spegne |
| 26 | Più GPU, tensor parallel, pulsante "Aggiorna llama.cpp" | 🟡 | Manca tutto questo (CarlEgid non scarica mai niente da solo, per scelta) |
| 27 | Connessioni a OpenAI / Anthropic / OpenRouter dal pannello; accesso con abbonamento Codex | 🟡 | Solo endpoint compatibili OpenAI, da impostazioni, spenti; niente Anthropic diretto |

### 4. Addestramento (in CarlEgid solo dalla chat)
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 28 | **Pagina di addestramento** con le sezioni Modello, Dataset, Parametri, Config | ❌ | Solo gli strumenti `finetune_run` / `finetune_read` dalla chat |
| 29 | Tipo di modello: testo, visione, audio, embedding | 🟡 | Solo testo (visione 🚫 I213 G) |
| 30 | QLoRA / LoRA / addestramento completo | 🟡 | Sceglie da solo tra QLoRA e LoRA; niente addestramento completo (con 8 GB non è praticabile) |
| 31 | Dataset da HF o caricati: PDF, DOCX, JSON, CSV, Parquet | 🟡 | Solo `train.jsonl` nel formato a messaggi |
| 32 | Formati alpaca / chatml / sharegpt; mappatura delle colonne, divisione, intervallo, anteprima dei token | 🟡 | Solo il formato a messaggi; nessuna mappatura né intervallo |
| 33 | Tutti i parametri: LR, alpha, dropout, moduli bersaglio, DoRA / RS-LoRA / LoftQ, scheduler, ottimizzatore | 🟡 | Puoi scegliere solo rank, epoche, lunghezza e seed; il resto è fisso nel codice |
| 34 | Salva e carica la configurazione in YAML | ❌ | — |
| 35 | **Grafici dal vivo**: loss, eval loss, LR, grad norm, GPU | 🟡 | Solo testo nella chat e un grafico PNG della loss (🚫 SI10) |
| 36 | W&B / TensorBoard durante l'addestramento | ❌ | Si possono solo importare log già fatti |
| 37 | Più LoRA addestrati insieme | ❌ | Ferma, salva e riprende sì |
| 38 | DPO / GRPO / AsyncGRPO; continuazione del pre-addestramento; FP8 | ❌ | (🚫 I213 G) |
| 39 | Fine-tuning di voci (TTS), embedding e immagini o video | ❌ | — |
| 40 | Addestramento su più GPU (DDP / FSDP2 / DeepSpeed) | ❌ | (c'è solo un ponte tra GPU di marche diverse in progetto: I214) |
| 41 | Token di Hugging Face | ❌ | — |

### 5. Data Recipes (costruttore di dati sintetici)
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 42 | **Tela a blocchi**: dati di partenza, LLM testo / JSON / codice / giudice, Jinja, validatori Python / SQL / JS, campionatori, MCP | ❌ | C'è solo l'esportazione delle chat riuscite di CarlEgid come dataset |
| 43 | Valida → anteprima → esecuzione completa → dataset pronto per l'addestramento → pubblica su HF | ❌ | — |

### 6. Export
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 44 | Scelta del checkpoint | 🟡 | Esporta solo l'adapter finale |
| 45 | GGUF imatrix, FP8 / INT8 / NVFP4 | 🟡 | Ha modello unito a 16 bit, LoRA GGUF, GGUF da Q4_K_M a Q8_0 in Ollama; manca imatrix (I213 E1) |
| 46 | Pubblica su Hugging Face | ❌ | Salva solo in locale e in Ollama |

### 7. Impostazioni, API, sicurezza
| # | Unsloth Studio | CarlEgid | Cosa manca |
|---|---|---|---|
| 47 | Endpoint `/v1`: completions, embeddings, immagini, audio, video | 🟡 | Ci sono chat, responses e messages; mancano gli altri |
| 48 | Monitor delle API (richieste, tempo al primo token, errori) | 🟡 | Solo le statistiche generali |
| 49 | Codici d'invito per nuovi utenti, QR per la rete locale | 🟡 | Gli account ci sono; codici e QR no |
| 50 | Sandbox per macOS | 🟡 | Solo Linux |
| 51 | Scansione dei modelli HF; approvazione di `trust_remote_code` | 🟡 | Rifiuta solo i file pickle |
| 52 | Dizionario della pronuncia | ❌ | Dettatura e lettura ad alta voce ci sono |
| 53 | Temi, caratteri, contrasto, sfondi; ricerca e sincronizzazione delle impostazioni | 🟡 | Solo chiaro, scuro e di sistema |
| 54 | Pagina per svuotare le cache; server MCP via HTTP | 🟡 | Il server MCP c'è, ma solo locale (stdio) |

**Già presenti in CarlEgid:**
- primo accesso con password;
- allegati di ogni tipo;
- ragionamento on/off;
- ricerca web;
- codice Python e Bash in sandbox;
- riparazione delle chiamate agli strumenti;
- cartelle di progetto sincronizzate;
- RAG con citazioni;
- Canvas;
- coda di messaggi, biforcazione della chat, chat temporanea;
- chiavi API;
- permessi Chiedi / Sempre / Nega.

### Le 10 mancanze più utili per te (un solo utente, RTX 3070 da 8 GB, Linux)
| # | Cosa | Rif. |
|---|---|---|
| 1 | Pagina di addestramento con grafici dal vivo | 28, 35 |
| 2 | Dataset in tutti i formati, con mappatura, divisione e anteprima | 31, 32 |
| 3 | Tutti i parametri regolabili, più configurazione YAML | 33, 34 |
| 4 | Costruttore di dati sintetici (Data Recipes): utile anche per il giudice delle correzioni delle persone | 42, 43 |
| 5 | Model Arena con due modelli fianco a fianco | 20 |
| 6 | Export con GGUF imatrix e scelta del checkpoint | 44, 45 |
| 7 | Addestramento DPO, che sfrutta direttamente le coppie frase sbagliata / frase corretta | 38 |
| 8 | Pagina Hub per modelli e dataset, scaricando solo con il tuo consenso | 10, 15 |
| 9 | Log su TensorBoard, che funziona anche offline | 36 |
| 10 | Pagine Audio, Traduzione e Video invece della sola chat | 11, 12 |

### Cosa ha CarlEgid che Unsloth Studio non ha
| # | Cosa |
|---|---|
| 1 | Persone sintetiche con un sé: emozioni, memoria, sonno e sogni, teoria della mente, impressioni di chi incontrano |
| 2 | Memoria a lungo termine con storia, confronto e ripristino, mappa delle memorie, LLM Wiki |
| 3 | Più di 40 agenti di dominio (scienza, legge, finanza, salute, musica, cucina…) con strumenti di calcolo offline |
| 4 | Agente di programmazione completo: Arena di tentativi, git e GitHub, VS Code e JetBrains, revisione del codice |
| 5 | Rete di sicurezza: niente si cancella senza consenso, cestino, punti di ripristino |
| 6 | Artefatti con versioni, condivisione e ruoli |
| 7 | Canali: Telegram, Discord, Matrix, Signal, email |
| 8 | Automazioni, calendario CalDAV, lavori notturni |
| 9 | Casa: Home Assistant, telecamere, sicurezza domestica, Garmin |
| 10 | Compagno vocale con parola di attivazione, avatar con labiale, voci clonate |
| 11 | Centinaia di formati di file (CAD, DICOM, FatturaPA, MIDI, GIS…) |
| 12 | Gestione intelligente della GPU: contesto adattivo, modelli caricati e scaricati secondo la memoria, llama.cpp che lascia spazio a Ollama |
| 13 | Fine-tuning sorvegliato: limiti di temperatura, energia e tempo, si ferma per lasciare spazio alla chat |
| 14 | Più utenti con la propria persona, privacy e 2FA |

Fonti (documentazione ufficiale Unsloth): [Get started](https://unsloth.ai/docs/new/studio/start), [Studio](https://unsloth.ai/docs/new/studio), [Chat](https://unsloth.ai/docs/new/studio/chat), [Data Recipes](https://unsloth.ai/docs/new/studio/data-recipe), [Export](https://unsloth.ai/docs/new/studio/export), [API](https://unsloth.ai/docs/basics/api), [Changelog](https://unsloth.ai/docs/new/changelog), [README GitHub](https://github.com/unslothai/unsloth)

---

## Evidence: read-only audit of the CarlEgid code (every row with files, settings, TODO ids)

# CarlEgid vs Unsloth Studio: the CarlEgid side

I worked read-only: I edited nothing and ran nothing. Every status below comes from the code and from `config/settings.yaml`. I count something as reachable by chat only when it is a tool the model can call. TODO IDs are written as `#number ID`, from `TODO_LIST.md`.

One finding shapes most of the table. CarlEgid has **no dedicated pages** for training, audio, translation or video. Those features exist only as chat tools. Fine-tuning works through `finetune_read` and `finetune_run`, in `engine/domains/science/mlresearch/tools/finetune.py` (feature "finetuning", in the full profile), and through the script `scripts/training/train_lora.py`.

## A. Launch and app
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| A1 | Native desktop app | 🟡 | `scripts/install/install_desktop.sh` makes a .desktop launcher plus autostart. It opens Chrome with `--app` (`scripts/launch/open_carlegid.sh`). There is also a PWA `interface/manifest.webmanifest` and a macOS `.command`. No packaged native app. | – |
| A2 | One command with port flag, LAN bind and `--secure` tunnel | 🟡 | `carlegid start` (`integrations/cli/carlegid_cli/launch.py`). Ports and the LAN bind are settings, not flags: `server.engine_port`, `interface_port`, `lan_access: false`. No tunnel; by design, requests from the Internet are refused and the VPN page (`remote_access.js`) is offered instead. | – |
| A3 | First-run password | ✅ | `server.account_required: true`: sign up at the first open (`engine/api/routes/system/auth.py` /register). TOTP 2FA is also available. | – |
| A4 | Onboarding wizard (name, theme, wallpaper) | 🟡 | Only a model-guide wizard (`model_guide.js`, `interface.first_run_wizard`) and person creation / gender choice. No theme or wallpaper step. | – |
| A5 | CLI train / inference / export / list-checkpoints | 🟡 | `carlegid ask/chat/run` covers inference. `train_lora.py --train/--resume/--export-ollama` covers training and export, but it is a script, not a `carlegid` subcommand. No list-checkpoints command (only `finetune_read list` in chat). | – |
| A6 | `unsloth run model:QUANT` | ❌ | Only `carlegid chat --model X` on a model already installed. | – |
| A7 | `unsloth start <agent>` | 🟡 | Settings > Integrations shows ready-to-paste configs for Codex CLI, Claude Code-compatible clients, OpenCode, Aider, Continue, Cline, Zed and JetBrains (`engine/integrations/client_configs.py`). `delegate_to_harness` runs pi / OpenCode / Hermes, but `coding_harnesses.enabled: false`. Nothing launches an agent for you. | – |
| A8 | brew / winget / docker; CPU-only; ROCm / XPU / MLX | 🟡 | Install is by script (`install_engine.sh` / `.ps1`). CPU-only works through Ollama (`ollama.cpu_max_reread_s`). AMD/Mac support comes only through Ollama. No MLX, no packages, no images. | #135 L8.2, #203 I214(3) |

## B. Navigation
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| B1 | Collapsible sidebar; chat search, delete, drag-reorder, pin; Projects | 🟡 | `sidebar.js` has collapse, search, rename, pin, archive and delete. `projects_bar.js` has projects with instructions and a folder. Ctrl+K opens the archive (`chat_archive.js`). Missing: drag-reorder. | – |
| B2 | Library page (all chats, images, videos, files) | 🟡 | The chat archive and the Artifacts page exist. CarlEgid's "Library" (`library_panel.js`) means agents, prompts and recipes. No unified media/files gallery. | – |
| B3 | Hub page (HF browse, trending, README, memory estimate, Run) | 🟡 | The model guide lists a catalogue with the VRAM fit for this machine, but only shows `ollama pull` commands to copy. In chat, `ml_hub` info/download fetches HF metadata and downloads with consent (`mlresearch/tools/hub.py`). No browse/search/trending page and no dataset hub. | – |
| B4 | Audio pages: Speak, Clone, Music, Transcribe, Edit, Separate, Convert | 🟡 | Every function exists, but only as a chat tool, never as a page. Tools: `text_to_audio`, `save_voice`/`speak_with_voice`, `generate_music` (ACE-Step on ComfyUI), `transcribe_audio`, the music agent's processing and Demucs stems (`domains/arts/music/tools/audio.py`, needs the model on disk), `audio_file convert`. | – |
| B5 | Translate page; Video page | 🟡 | Same situation, chat only: the translation agent (`domains/humanities/translation`), and `generate_video`/`extend_video`/`add_audio_to_video`/`analyze_video`. | – |
| B6 | Command palette Ctrl+P | 🟡 | The "/" slash menu (`slash_commands.js`), Ctrl+K archive and rebindable shortcuts (`state/keybindings.js`). No action palette. | – |
| B7 | About 24 UI languages | 🟡 | 9 languages: en plus de, es, fr, it, ja, pt, ru, zh (`interface/i18n`). | #35 R28.5 (corrections only) |

## C. Chat
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| C1 | Model picker: HF search, recommended, custom dir, Fine-tuned tab, quant picker, delete files | 🟡 | Present: recommended models (model guide), `paths.models_dir` with GGUF import into Ollama (`model_selector.js`, `/api/models/import`), context choice. Missing: HF search, Fine-tuned tab, quant picker, delete model files. | – |
| C2 | Auto-detect HF / LM Studio models; ModelScope | ❌ | Only GGUF files found in `models_dir`. | – |
| C3 | Load safetensors / GGUF / LoRA / MLX / diffusion / text-diffusion | 🟡 | GGUF works (Ollama, `llamacpp.local_models`). GGUF LoRA adapters work on llama-server. Safetensors run only through the steering worker (`steering.models: []`, off). Diffusion runs only as ComfyUI tools. No MLX, no text-diffusion. | #237 SI5 🚫 |
| C4 | Attach images, audio, PDF, DOCX, code | ✅ | Composer uploads plus a very large set of format readers (`engine/formats`). | – |
| C5 | Thinking toggle | ✅ | Effort selector: Fast means no reasoning, Deep/Heavy means reasoning (`state/effort_levels.js`). | – |
| C6 | Web search (DuckDuckGo) | ✅ | `engine/tools/web/web.py` (html.duckduckgo.com). | – |
| C7 | Deep Research with plan review/edit, allow/block sites, cited report | 🟡 | `deep_research` tool (`agents/specialists/deep_research.py`) writes a cited report in MD and Word. The user cannot review or edit the plan, and research has no per-run allow/block sites (`browser_agent.blocked_domains` covers only the browser tool). | – |
| C8 | Sandboxed Python + Bash | ✅ | bubblewrap "task" profile with network off by default and cgroup/prlimit limits (`engine/sandbox/core`, `agent.sandbox*`). | – |
| C9 | Auto-heal malformed tool calls; more than 25 calls per turn | ✅ | `agents/loop/tool_call_repair.py`. `agent.max_steps: 15` rounds, `coding_max_steps: 50`. | – |
| C10 | Auto inference settings (temp, top-p, top-k, MTP, system prompt, chat template, auto context) | 🟡 | Present: adaptive context (`ollama.adaptive_context`), MTP draft (`llamacpp.local_models.draft`), behaviour profiles with temperature/top-p, user/project instructions. Per-family vendor sampling exists but is off (`agent.family_sampling`) and covers coding turns only. Missing: top-k in the UI, editing the base system prompt, editing the chat template. | – |
| C11 | Model Arena, two models side by side | ❌ | CarlEgid's Arena is N coding attempts by one model (`arena_card.js`, `arena_turn.py`). | – |
| C12 | Project sources: folder sync, rebuild index, 10k-file limit | ✅ | Documents panel: per-folder sync and refresh interval (in hours, not every 30 s), re-index, 20,000 files per source (`knowledge/index_model.py`). | – |
| C13 | RAG with hybrid search, citations, PDF preview | ✅ | BM25 plus dense search plus reranker, a grounding check, and [n] citations that open the PDF at its page (`evidence_card.js`). | – |
| C14 | Canvas (HTML cards) | ✅ | Canvas plus Artifacts (React, Mermaid, SVG, slides). | – |
| C15 | Fork; queue; edit and re-run; temporary chat; Preserve-Thinking | 🟡 | Present: "New chat from here" (`chat_message_actions.js`), `queued_messages.js`, editing a message, temporary chat. Missing: a Preserve-Thinking toggle. | – |
| C16 | Parallel chats; auto compaction; scheduled tasks; Skills with @ and editor | 🟡 | Present: `server.max_parallel_turns: 3`, compaction plus virtual context, automations/calendar, SKILL.md skills (`agent.portable_skills`) via "/", and @agents / @file. The Skills tab only views, exports and deletes: no editor. | – |
| C17 | Images and videos in chat; export to HTML / PDF / JSONL | 🟡 | Images and videos in chat work. Export is Markdown and JSON only (`conversations.py` /export). | – |
| C18 | In-chat browser; browser use; computer use | 🟡 | Browser use works (Playwright `browser`, plus the user's own browser through the extension). Computer use works (desktop feature). No browser pane inside the chat. | – |
| C19 | Toggles: cache RAM, mmap, mlock, checkpoints, speculative, KV type, vision | 🟡 | Present: KV type (`llamacpp.cache_type`, the Ollama tuning page), speculative (`llamacpp.speculative: auto`). The rest can only be passed through `llamacpp.extra_args`: no toggles. No vision on/off. The llama.cpp backend is opt-in (`llamacpp.models: []`). | #369 T24 |
| C20 | Custom llama.cpp builds and args; VRAM / per-GPU / per-layer; MoE offload; tensor parallel; presets; Update button | 🟡 | Present: `llamacpp.binary`, `extra_args`, `n_cpu_moe: auto`, per-model `n_gpu_layers`/context/draft in `local_models`, `ollama.gpu_layers`. Missing: per-GPU split, tensor parallel, an update button (CarlEgid never downloads by design). | – |
| C21 | Connections to OpenAI / Anthropic / Ollama / vLLM / OpenRouter; Codex sign-in | 🟡 | Ollama is native. Other providers work through OpenAI-compatible endpoints (`remote_models.enabled: false`, configured only in settings.local.yaml or the API, no UI) and expert calls (`agent.expert_calls: off`). No native Anthropic provider, no Codex subscription sign-in. | – |

## D. Training (chat tools only, no UI)
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| D1 | Model type text / vision / audio / embeddings | 🟡 | Text causal language models only (`scripts/training/lora_worker.py`, AutoModelForCausalLM / FastLanguageModel). | #285 I213 G 🚫 (vision later) |
| D2 | QLoRA / LoRA / full | 🟡 | The plan picks QLoRA or LoRA from the memory it measures (`train_lora.py:311`). No full fine-tune. | – |
| D3 | HF token field | ❌ | `HF_TOKEN` is even stripped from the sandbox (`sandbox/core/mounts.py`). | – |
| D4 | Dataset from HF (search) or upload: PDF, DOCX, JSONL, JSON, CSV, Parquet | 🟡 | Training reads only a folder with `train.jsonl` / `validation.jsonl` (chat messages). `ml_hub download` fetches files with consent. CSV and Parquet are read only for analysis (`datasets.py`). | – |
| D5 | Formats auto / alpaca / chatml / sharegpt | 🟡 | Only the OpenAI "messages" format, with tools, through the model's chat template. | – |
| D6 | Subset, split, slice, column mapping, token preview | 🟡 | A separate validation file; a `sample.md` the owner must read (`sample_unread`); leakage and dataset card (`ml_data`). No mapping or slicing. | – |
| D7 | Full hyperparameter set | 🟡 | The user sets only rank, epochs, max_seq and seed (`tools/specs.py` LORA). Fixed in code: alpha = 2×rank, LR 2e-4, cosine schedule, 5 % warmup. The plan sets batch and grad accumulation. Settings cover packing (`training_packing: false`), optimizer (`training_optimizer`), checkpoint steps, recompute. Loss is on completions only, always. No dropout, no DoRA / RS-LoRA / LoftQ, no target modules or scheduler choice. There is a small LR×rank search (`--search`). | – |
| D8 | W&B / TensorBoard logging | ❌ | `report_to=[]`. Only offline TB/W&B runs can be imported (`ml_log import_*`). | – |
| D9 | Save / load YAML config | ❌ | – | – |
| D10 | Live monitoring (loss, LR, grad norm, eval charts, GPU monitor, ETA) | 🟡 | `finetune_read status` returns text: step, loss, tokens/s, VRAM, temperature, ETA, energy (`training/job_status.py`). There is a per-epoch eval curve and a loss chart PNG (`ml_train status`). No live charts, LR, grad norm or EMA. | #242 SI10 🚫 |
| D11 | Stop & Save; follow from phone; history; resume; multi-LoRA batching | 🟡 | Present: stop with checkpoint, list/compare, resume. A phone can follow only through the chat (LAN/Telegram). No multi-LoRA training. | – |
| D12 | GRPO / AsyncGRPO / DPO; continued pretraining; FP8 | ❌ | – | #285 I213 G 🚫 |
| D13 | TTS, embedding, diffusion LoRA fine-tuning | ❌ | – | – |
| D14 | Multi-GPU (DDP / FSDP2 / DeepSpeed) | ❌ | Only a cross-vendor bridge is planned, which is a different thing. | #138/#140 I214, #516 T56 |

## E. Data Recipes
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| E1 | Visual block canvas (seed, LLM, Jinja, validators, samplers, MCP) | ❌ | Closest thing: `scripts/training/export_trajectories.py` builds a dataset from CarlEgid's own successful chats. | – |
| E2 | Validate → preview → run; into the dataset picker; publish to HF | ❌ | – | – |

## F. Export
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| F1 | Pick run and checkpoint | 🟡 | You pick the run by its handle. Only the final adapter is exported (`tools/lora_export.py`). | – |
| F2 | Merged 16-bit / LoRA only / GGUF (imatrix, GGUF LoRA, FP8/INT8/NVFP4) | 🟡 | Present: merged 16-bit safetensors (`lora_merge.py`), adapter route, GGUF LoRA (`convert_lora_to_gguf`), merged GGUF Q4_K_M–Q8_0 into Ollama (`lora_ollama.py`). Missing: imatrix, FP8/INT8/NVFP4. | #512 I213 E1 (imatrix) |
| F3 | Save locally / push to HF | 🟡 | Saved locally in the run folder and in Ollama. No push to HF. | – |

## G. Settings, API and security
| # | Unsloth feature | Status | Evidence, or what is missing | TODO |
|---|---|---|---|---|
| G1 | API keys (sk-, expiry, revoke) | ✅ | `routes/system/api_keys.py`: scopes, expiry, revoke, last used; `api_keys_settings.js`. | – |
| G2 | OpenAI and Anthropic endpoints on one port | 🟡 | `/v1` models, chat/completions, responses, messages, messages/count_tokens (`engine/api/compat`). Missing: completions, embeddings, images, audio speech/transcription, videos. | – |
| G3 | /docs page; API monitor | 🟡 | FastAPI's default `/docs` on the engine port, plus `docs/openapi.json`. The Statistics panel shows turns, tokens/s per model and tool failures. No per-request monitor with TTFT or errors (OTel `telemetry` is off). | – |
| G4 | Multi-user with setup codes; LAN QR; remote password | 🟡 | Present: accounts, owner-created users, `remote_registration`, sessions. `lan_access: false` by default. No invite/setup codes. The only QR is for TOTP, not for LAN access. | – |
| G5 | Permission modes with Allow / Always / Deny | ✅ | `permission_mode.js` (ask / accept_edits / plan / full), per-tool auto/ask/off in settings, `permission_dialog.js`. | – |
| G6 | OS sandbox (bubblewrap / Seatbelt), per-call limits | 🟡 | Linux bubblewrap plus limits works. No Seatbelt for macOS. | – |
| G7 | HF malware scan; trust_remote_code approval | 🟡 | Pickle checkpoints are refused at download and read with a restricted unpickler. No scan, no remote-code approval flow. | – |
| G8 | Voice: dictation, pronunciation dictionary, read aloud | 🟡 | Dictation with a custom vocabulary (`dictation_vocabulary.py`) and read aloud work. No pronunciation dictionary. | – |
| G9 | Themes, fonts, contrast, motion, backgrounds; settings search and sync | 🟡 | Only system / light / dark (`user_menu.js`), honouring reduced-motion in CSS. Preferences live only in localStorage. No search, no sync. | – |
| G10 | Cache-clearing page; opt-in MCP server endpoint | 🟡 | No cache page: only "Free memory" (unload models) and the Trash. The MCP server is present but on stdio (`carlegid mcp-serve`, `integrations.mcp_serve`), not an HTTP endpoint. | – |

## Missing and partial items, ranked by value to the owner (one local user, 8 GB RTX 3070, Linux)
1. A training panel with live charts for loss, eval loss, LR, grad norm and GPU (D10). Fine-tuning exists, but you can only see it through chat text. (#242 SI10 🚫)
2. Training data ingestion: alpaca / sharegpt / CSV / Parquet / HF datasets, column mapping, split and slice, token preview (D4–D6).
3. Exposed hyperparameters (LR, alpha, dropout, target modules, DoRA / RS-LoRA) and saving/loading the YAML config (D7, D9).
4. Export: imatrix GGUF and choosing a checkpoint (F1, F2). (#512 I213 E1)
5. A synthetic-data builder of the Data Recipes kind, which pairs well with the trajectory export (E1, E2).
6. A Model Arena with two models side by side, which suits the owner's A/B habit (C11).
7. DPO / GRPO preference and RL training (D12). (#285 🚫)
8. A consent-gated HF Hub page: search, README, memory estimate, download (B3, C1, C2).
9. Live training logging to TensorBoard, which works offline (D8).
10. Deep Research plan review/edit and per-run allow/block sites (C7).
11. Per-model auto sampling turned on, top-k in the UI, an editable chat template (C10; `agent.family_sampling`).
12. More `/v1` endpoints: embeddings, completions, audio, images (G2).
13. Chat export to HTML / PDF / JSONL (C17).
14. A per-request API monitor with TTFT and errors (G3).
15. A Skills editor (C16).
16. llama.cpp toggles (mlock, mmap, cache-ram, checkpoints, vision) instead of `extra_args` (C19).
17. A Ctrl+P command palette and settings search (B6, G9).
18. An in-chat browser pane (C18).
19. Remote providers configurable from the UI, a native Anthropic provider (C21).
20. A unified Library / media gallery, and dedicated audio, translate and video pages (B2, B4, B5).
21. A QR code for LAN access, and invite codes (G4).
22. A pronunciation dictionary (G8).
23. Vision, embedding and TTS fine-tuning (D1, D13).
24. Themes and backgrounds, an onboarding wizard, more UI languages (G9, A4, B7).
25. Drag-reorder of chats (B1).
26. CLI train / export / list-checkpoints subcommands, `run model:QUANT`, an agent launcher (A5–A7).
27. A cache-clearing page, an HTTP MCP endpoint (G10).
28. HF token, malware scan beyond pickles, trust_remote_code approval (D3, G7).
29. Deleting model files from the UI. This collides with the never-delete rule, so it would need the Trash and consent (C1).
30. Low value here: packaged installs and a native app, MLX / ROCm / XPU, Seatbelt, multi-GPU / FSDP, tensor parallel, FP8 / NVFP4, full fine-tune (impractical on 8 GB), ModelScope / LM Studio, text-diffusion, a Cloudflare tunnel (against CarlEgid's no-Internet-access design), Codex subscription sign-in (A1, A2, A8, D14, G6).

## Top 15 things CarlEgid has that Unsloth Studio does not
1. Synthetic persons with their own self: personality, emotions, memory, sleep and dreams, theory of mind, and an impression of each person they meet.
2. Long-term memory with history and compare/restore, a memory map, learned skills, and permanent and project instructions.
3. More than 40 domain agents (science, engineering, law, finance, health, music, cooking and more), each with computed, offline tools.
4. A full coding agent: isolated-attempt Arena, best-of-N and tree search, git and GitHub flow, language servers, VS Code, JetBrains and ACP clients, review.
5. A safety net: files are never deleted without consent, plus Trash, restore points, a permission rule engine, and an Internet block button per user.
6. Artifacts: React, slides, documents and diagrams, with versions, sharing, roles and collaboration.
7. Channels: Telegram, Discord, Matrix, Signal, email, push notifications, shared links.
8. Automations: calendar with CalDAV, nightly batch jobs, briefings, webhooks, /loop.
9. Home Assistant, RTSP/ONVIF cameras, home-safety signals, Garmin data.
10. A voice companion: wake word, barge-in, an avatar with lip sync, record mode, cloned voices for replies.
11. Hundreds of file formats read and written: CAD, DICOM, FatturaPA, signatures, MIDI and notation, GIS, scientific files.
12. Document RAG with OCR, reranker, grounding check and an evidence card, plus an LLM Wiki.
13. A GPU-aware scheduler: an adaptive context from a VRAM planner, model residency and queueing, a light lane, llama.cpp yielding VRAM to Ollama.
14. A fine-tuning supervisor: thermal, energy and time caps, yielding to chat, "only when away", MCP job handles and resource links, training on its own successful trajectories.
15. Multi-user privacy: a person per user, an AI-disclosure notice, network users with no access to the computer, TOTP 2FA, scoped API keys.

Key files:
- `/home/user/PYTHON CODE/CarlEgid_MCB/engine/domains/science/mlresearch/tools/finetune.py`
- `/home/user/PYTHON CODE/CarlEgid_MCB/scripts/training/lora_worker.py`
- `/home/user/PYTHON CODE/CarlEgid_MCB/engine/api/compat/`
- `/home/user/PYTHON CODE/CarlEgid_MCB/config/settings.yaml` (sections `llamacpp`, `remote_models`, `mlresearch`, `server`)
- `/home/user/PYTHON CODE/CarlEgid_MCB/interface/js/components/`
