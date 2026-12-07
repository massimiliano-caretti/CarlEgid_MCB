/**
 * Voice commands for the reading: "speak slower / faster / shorter" said in a voice conversation.
 *
 * parseSpeechCommand(text) recognises the command deterministically on the transcribed voice message (no model
 * call): the whole message must be the command, possibly with a few polite words around it ("please", "per favore",
 * "CarlEgid, ..."), so a real request that only mentions speed ("why is light faster than sound?") is never caught.
 * Result: "slower" | "faster" | "shorter" | "longer" | "reset" | null. The engine applies it to the chat
 * (/api/speech/override, engine/assistant/speech/speech_override.py) instead of sending it as a normal turn.
 *
 * Languages: English and Italian, plus the most common phrasings in Spanish, French, German, Dutch, Polish,
 * Swedish, Greek, Romanian, Czech, Hungarian, Ukrainian and Korean (LANG-1: every phrase a hint of the interface tells
 * the user to say or type, in each catalog, is one of them; the bare words also serve "/speech <word>").
 *
 * parseTurnCommand(text) recognises, the same way, the commands that steer the running turn: "stop" (the Stop
 * button), "continue" (Continue from where you stopped) and "show me the diff" / "fammi vedere il diff" (the changes
 * panel), in every interface language. Result: "stop" | "continue" | "diff" | null.
 *
 * The patterns are written in the normalised form (normalizeCommandText): no accents (ą ę ó ő ș ț ά -> a e o o s t α,
 * й -> и, ї -> і), but ł and the Greek final ς stay.
 */

const MAX_WORDS = 9;                      // a longer message is a request, not a command

// Polite words and the wake word around the command (removed before matching)
const FILLERS = [
  "ehi carlegid", "hey carlegid", "ok carlegid", "carlegid", "please", "can you", "could you", "would you", "a bit", "a little",
  "per favore", "per piacere", "puoi", "potresti", "un po", "un poco", "ti prego",
  "por favor", "puedes", "un poco", "sil te plait", "sil vous plait", "un peu", "bitte", "etwas", "ein bisschen",
  "alsjeblieft", "alstublieft", "kun je", "een beetje", "prosze", "mozesz", "troche", "snalla", "kan du", "lite",
  "παρακαλω", "μπορεις", "λιγο", "te rog", "poti", "putin", "prosim", "muzes", "trochu", "kerlek", "legyszi",
  "egy kicsit", "kicsit", "будь ласка", "трохи", "좀", "조금",
];

// Each command: phrasings of the whole (normalised) message
const PATTERNS = {
  slower: [
    /^(speak|talk|read|go|say it) (more )?(slower|slowly|more slowly)$/, /^(slower|slow down|more slowly)$/,
    /^(parla|leggi|vai|parli) (piu )?(lento|lenta|lentamente|piano|adagio)$/, /^(piu (lento|lentamente|piano)|rallenta)$/,
    /^(habla|lee|ve) (mas )?(despacio|lento|lentamente)$/, /^mas (despacio|lento)$/,
    /^(parle|parlez|lis|lisez) (plus )?lentement$/, /^(plus lentement|ralentis|ralentissez)$/,
    /^(sprich|lies) (langsamer|langsam)$/, /^langsamer$/,
    /^((spreek|praat|lees) )?langzamer$/, /^((mow|czytaj) )?wolniej$/, /^zwolnij$/, /^((tala|las) )?langsammare$/,
    /^((μιλα|διαβαζε) )?πιο αργα$/, /^((vorbeste|citeste) )?mai (incet|rar)$/, /^((mluv|cti) )?pomaleji$/,
    /^((beszelj|olvass) )?lassabban$/, /^((говори|читаи) )?повільніше$/, /^(더 )?천천히( (말해|읽어)( 줘)?)?$/,
  ],
  faster: [
    /^(speak|talk|read|go|say it) (faster|quicker|more quickly)$/, /^(faster|speed up|more quickly|quicker)$/,
    /^(parla|leggi|vai|parli) (piu )?(veloce|velocemente|svelto|in fretta)$/, /^(piu (veloce|velocemente)|accelera)$/,
    /^(habla|lee|ve) (mas )?(rapido|deprisa|rapidamente)$/, /^mas (rapido|deprisa)$/,
    /^(parle|parlez|lis|lisez) (plus )?(vite|rapidement)$/, /^(plus vite|accelere|accelerez)$/,
    /^(sprich|lies) schneller$/, /^schneller$/,
    /^((spreek|praat|lees) )?sneller$/, /^((mow|czytaj) )?szybciej$/, /^przyspiesz$/, /^((tala|las) )?snabbare$/,
    /^((μιλα|διαβαζε) )?πιο γρηγορα$/, /^((vorbeste|citeste) )?mai repede$/, /^((mluv|cti) )?rychleji$/,
    /^((beszelj|olvass) )?gyorsabban$/, /^((говори|читаи) )?швидше$/, /^(더 )?빠르게( (말해|읽어)( 줘)?)?$/, /^빨리 말해( 줘)?$/,
  ],
  shorter: [
    /^(be|keep it|keep them|answer|speak|talk) (more )?(short|shorter|brief|briefer|concise|more concise)$/,
    /^(shorter|briefer)( answers| replies)?$/, /^(short|brief) (answers|replies)$/,
    /^(sii|rispondi|parla|resta) (piu )?(breve|brevi|corto|conciso|concisa|sintetico|sintetica)$/,
    /^(risposte|risposta) (piu )?(brevi|breve|corte|corta|concise|sintetiche)$/, /^(piu (breve|corto|conciso|sintetico)|accorcia)$/,
    /^(se|responde|habla) (mas )?(breve|corto|conciso)$/, /^respuestas (mas )?(cortas|breves)$/,
    /^(sois|soyez|reponds|repondez) (plus )?(bref|breve|court|concis)$/, /^reponses (plus )?(courtes|breves)$/,
    /^(fasse dich|antworte) (kurzer|kurz)$/, /^kurzere antworten$/,
    /^(korter|kortere antwoorden)$/, /^((mow|odpowiadaj) )?krocej$/, /^krotsze odpowiedzi$/, /^kortare( svar)?$/,
    /^πιο συντομ(α|ες απαντησεις)$/, /^(raspunsuri )?mai scurt(e)?$/, /^(raspunde )?mai scurt$/, /^kratsi( odpovedi)?$/,
    /^(mluv |odpovidej )?(strucneji|kratce)$/, /^rovidebb(en| valaszok)$/, /^(коротше|коротші відповіді)$/,
    /^(더 )?짧게( (말해|답해)( 줘)?)?$/,
  ],
  longer: [
    /^(longer|more detailed) (answers|replies)$/, /^(be|answer) more detailed$/, /^(give|go into) more detail(s)?$/,
    /^(risposte|risposta) (piu )?(lunghe|lunga|dettagliate|dettagliata)$/, /^(sii|rispondi) (piu )?(dettagliato|dettagliata|esauriente)$/,
    /^respuestas (mas )?(largas|detalladas)$/, /^reponses (plus )?(longues|detaillees)$/, /^ausfuhrlichere antworten$/,
    /^(langere antwoorden|uitgebreider)$/, /^(dłuzej|dłuzsze odpowiedzi|bardziej szczegołowo)$/,
    /^(langre( svar)?|mer detaljerat)$/, /^πιο (εκτενως|εκτενεις απαντησεις|αναλυτικα)$/,
    /^(raspunsuri )?mai (lung|lungi|detaliat)$/, /^(delsi|delsi odpovedi|podrobneji)$/,
    /^(hosszabban|hosszabb valaszok|reszletesebben)$/, /^(довше|довші відповіді|детальніше)$/,
    /^(더 )?(길게|자세히)( (말해|답해)( 줘)?)?$/,
  ],
  reset: [
    /^(normal|usual) (speed|voice|pace)$/, /^(speak|talk|read) (normally|at normal speed)$/, /^reset (the )?(voice|speech|speed)$/,
    /^(velocita|voce) normale$/, /^(parla|leggi) (normalmente|normale|come prima)$/, /^(ripristina|resetta) (la )?(voce|velocita)$/,
    /^velocidad normal$/, /^habla normal(mente)?$/, /^vitesse normale$/, /^parle normalement$/,
    /^normale geschwindigkeit$/, /^sprich normal$/,
    /^normale snelheid$/, /^spreek normaal$/, /^reset (de )?(stem|snelheid)$/,
    /^normalna (szybkosc|predkosc)$/, /^mow normalnie$/, /^resetuj( (głos|szybkosc))?$/,
    /^normal hastighet$/, /^tala normalt$/, /^aterstall( (rosten|hastigheten))?$/,
    /^κανονικη ταχυτητα$/, /^μιλα κανονικα$/, /^επαναφορα$/,
    /^viteza normala$/, /^vorbeste normal$/, /^(reseteaza|resetare)( (vocea|viteza))?$/,
    /^normalni rychlost$/, /^mluv normalne$/, /^obnovit( rychlost)?$/,
    /^normal sebesseg$/, /^beszelj normalisan$/, /^visszaallitas$/,
    /^звичаина швидкість$/, /^говори звичаино$/, /^скинути$/, /^скинь (голос|швидкість)$/,
    /^보통 속도(로( (말해|읽어)( 줘)?)?)?$/, /^원래 속도(로)?$/,
  ],
};

// Each turn command: phrasings of the whole (normalised) message, in the 8 interface languages
const TURN_PATTERNS = {
  stop: [
    /^(stop|stop it|stop now|stop there|halt|abort|cancel it)$/, /^(fermati|ferma|fermo|basta|interrompi|annulla)( tutto| subito| qui)?$/,
    /^(para|parate|detente|cancela)$/, /^(arrete|arretez|arrete toi|stop)$/, /^(stopp|halt|anhalten|abbrechen|hor auf)$/,
    /^(pare|para|cancela)$/, /^(стоп|останови|остановись|хватит)$/, /^(停|停止|停下)$/, /^(止めて|ストップ|やめて|中止)$/,
    /^(stoppen|hou op|afbreken)$/, /^(zatrzymaj( sie)?|przestan|dosc|anuluj)$/, /^(stoppa|sluta|avbryt)$/,
    /^(σταματα|σταματησε|στοπ|φτανει|ακυρωσε)$/, /^(opreste( te)?|ajunge|anuleaza)$/, /^(zastav( se)?|prestan|dost)$/,
    /^(allj( meg)?|eleg|megallj)$/, /^(зупинись|зупини|досить|скасуи)$/, /^(멈춰|그만|중지|정지|스톱)$/,
  ],
  continue: [
    /^(continue|go on|keep going|carry on)$/, /^(continua|vai avanti|prosegui|avanti)$/, /^(continua|sigue|adelante)$/,
    /^(continue|continuez|vas y|allez y)$/, /^(weiter|mach weiter|weitermachen|fortfahren)$/, /^(continua|continue|segue|prossiga)$/,
    /^(продолжа[йи]|продолжи|дальше)$/, /^(继续)$/, /^(続けて|続行)$/,
    /^(ga door|ga verder|doorgaan)$/, /^(kontynuuj|mow dalej|dalej)$/, /^(fortsatt|kor vidare)$/,
    /^(συνεχισε|προχωρα)$/, /^(continua|mergi mai departe|mai departe)$/, /^(pokracuj|dal)$/,
    /^(folytasd|tovabb|csak tovabb)$/, /^(продовжуи|продовж|далі)$/, /^(계속(해)?( 줘)?|계속 해( 줘)?)$/,
  ],
  diff: [
    /^(show me|show|open) (the )?(diff|changes)$/, /^(fammi vedere|mostrami|fai vedere|apri) (il diff|le modifiche|i cambiamenti)$/,
    /^(muestrame|ensename|abre) (el diff|los cambios)$/, /^(montre moi|affiche|ouvre) (le diff|les modifications|les changements)$/,
    /^(zeig mir|zeige|offne) (den diff|die anderungen)$/, /^(mostre me|me mostra|abre) (o diff|as alteracoes|as mudancas)$/,
    /^(покажи) (дифф|изменения)$/, /^(显示差异|显示修改|给我看差异)$/, /^(差分を見せて|変更を見せて|差分を表示)$/,
    /^laat (me |mij )?(de diff|de wijzigingen) zien$/, /^toon (de diff|de wijzigingen)$/,
    /^pokaz (mi )?(diff|zmiany)$/, /^visa (mig )?(diffen|andringarna)$/, /^δειξε (μου )?(το diff|τις αλλαγες)$/,
    /^arata mi (diff ul|modificarile|schimbarile)$/, /^ukaz (mi )?(diff|zmeny)$/,
    /^mutasd (meg )?(a diffet|a valtozasokat)$/, /^покажи (мені )?(diff|зміни)$/,
    /^(변경 사항|diff|차이)(을|를)? 보여( 줘)?$/,
  ],
};

/** Lower case, no accents, no punctuation, single spaces. */
export function normalizeCommandText(text) {
  return String(text || "")
    .toLowerCase()
    .normalize("NFD").replace(/[̀-ͯ]/g, "")
    .normalize("NFC")                     // Hangul syllables and kana with their marks (ブ, プ) composed again
    .replace(/['’]/g, "")
    .replace(/[^\p{L}\p{N}\s]+/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export const SPEECH_COMMANDS = Object.keys(PATTERNS);

/** "/speech <argument>": a command id ("slower") or a phrase ("parla più piano"); null when it is neither. */
export function speechCommandFrom(argument) {
  const normalized = normalizeCommandText(argument);
  return SPEECH_COMMANDS.includes(normalized) ? normalized : parseSpeechCommand(argument);
}

/** The command of `table` the whole message expresses (polite words and the wake word removed), or null. */
function matchWhole(text, table) {
  let normalized = normalizeCommandText(text);
  if (!normalized || normalized.split(" ").length > MAX_WORDS) return null;
  for (const filler of FILLERS) normalized = ` ${normalized} `.replaceAll(` ${filler} `, " ").trim();
  normalized = normalized.replace(/\s+/g, " ");
  for (const [command, patterns] of Object.entries(table)) {
    if (patterns.some((pattern) => pattern.test(normalized))) return command;
  }
  return null;
}

/** The speech command the whole message expresses, or null for a normal message. */
export function parseSpeechCommand(text) {
  return matchWhole(text, PATTERNS);
}

/** The turn command the whole message expresses ("stop" | "continue" | "diff"), or null for a normal message. */
export function parseTurnCommand(text) {
  return matchWhole(text, TURN_PATTERNS);
}
