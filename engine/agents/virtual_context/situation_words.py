"""
The cue words of the situation model (situation.py, TODO_PERSONALITY R15.1), in the nine languages of the interface
(English and the eight catalogs: it, de, es, fr, pt, ru, ja, zh). Rules only: a cue is a word or a phrase, never a
model call. The Latin-script languages match whole words (case-insensitive); Russian matches word STEMS (its endings
change with the case); Japanese and Chinese match substrings (no spaces between words).

A cue list is a modelling choice, documented as such: it misses paraphrases, so every rule that reads it only ADDS a
line (a missed cue = the product as before), never removes anything the person said.
"""

from __future__ import annotations

import re

LATIN = ("en", "it", "de", "es", "fr", "pt")
STEMMED = ("ru",)
UNSPACED = ("ja", "zh")

# "Keep this": the person marks what follows as worth remembering (the strongest cue of a key fact)
REMEMBER = {
    "en": ["remember", "don't forget", "do not forget", "important", "keep in mind", "note that", "before i forget",
           "make a note"],
    "it": ["ricorda", "ricordati", "ricordare", "ricordarlo", "non dimenticare", "importante", "ti segno", "segnati",
           "segna", "tieni a mente", "tieni presente", "prima che mi dimentichi", "mi serve ricordare"],
    "de": ["merk dir", "merke dir", "vergiss nicht", "wichtig", "bevor ich es vergesse", "notier", "notiere"],
    "es": ["recuerda", "acuérdate", "no olvides", "importante", "apunta", "ten en cuenta", "antes de que se me olvide"],
    "fr": ["souviens-toi", "rappelle-toi", "n'oublie pas", "important", "importante", "note que", "retiens",
           "avant que j'oublie"],
    "pt": ["lembra", "lembre", "lembre-se", "não esqueça", "não te esqueças", "importante", "anota", "guarda isso"],
    "ru": ["запомни", "не забудь", "важн", "имей в виду"],
    "ja": ["覚えて", "忘れないで", "大事", "重要", "メモして"],
    "zh": ["记住", "别忘了", "不要忘记", "重要", "记一下"],
}

# People (and pets) the person names by their relation to them: the "who" of a situation
RELATIONS = {
    "en": ["mother", "mom", "mum", "father", "dad", "sister", "brother", "wife", "husband", "son", "daughter",
           "partner", "girlfriend", "boyfriend", "friend", "boss", "colleague", "grandmother", "grandfather", "grandma",
           "grandpa", "aunt", "uncle", "cousin", "neighbour", "neighbor", "cat", "dog", "niece", "nephew"],
    "it": ["madre", "mamma", "padre", "papà", "sorella", "fratello", "moglie", "marito", "figlio", "figlia",
           "compagno", "compagna", "fidanzato", "fidanzata", "amico", "amica", "capo", "collega", "nonna", "nonno",
           "zia", "zio", "cugino", "cugina", "gatto", "gatta", "cane", "nipote"],
    "de": ["mutter", "mama", "vater", "papa", "schwester", "bruder", "ehefrau", "ehemann", "sohn", "tochter",
           "freund", "freundin", "chef", "chefin", "kollege", "kollegin", "oma", "opa", "tante", "onkel", "nachbar",
           "nachbarin", "katze", "hund"],
    "es": ["madre", "mamá", "padre", "papá", "hermana", "hermano", "esposa", "esposo", "marido", "hijo", "hija",
           "novia", "novio", "amigo", "amiga", "jefe", "jefa", "colega", "abuela", "abuelo", "tía", "tío", "vecino",
           "vecina", "gato", "gata", "perro"],
    "fr": ["mère", "maman", "père", "sœur", "soeur", "frère", "mari", "fils", "fille", "copain", "copine", "ami",
           "amie", "patron", "patronne", "collègue", "grand-mère", "grand-père", "tante", "oncle", "voisin", "voisine",
           "chien", "chatte"],
    "pt": ["mãe", "pai", "irmã", "irmão", "esposa", "marido", "filho", "filha", "namorada", "namorado", "amigo",
           "amiga", "chefe", "colega", "avó", "avô", "tia", "tio", "vizinho", "vizinha", "gato", "gata", "cachorro",
           "cão"],
    "ru": ["мам", "мать", "отец", "отц", "пап", "сестр", "брат", "жен", "муж", "сын", "доч", "друг", "подруг",
           "начальни", "коллег", "бабушк", "дедушк", "тёт", "тет", "дяд", "сосед", "кошк", "кот", "собак"],
    "ja": ["母", "父", "姉", "妹", "兄", "弟", "妻", "夫", "息子", "娘", "友達", "友人", "上司", "同僚", "祖母", "祖父",
           "猫", "犬", "彼女", "彼氏"],
    "zh": ["妈妈", "母亲", "爸爸", "父亲", "姐姐", "妹妹", "哥哥", "弟弟", "妻子", "老婆", "丈夫", "老公", "儿子",
           "女儿", "朋友", "老板", "同事", "奶奶", "爷爷", "外婆", "外公", "猫", "狗", "女朋友", "男朋友"],
}

# Events of a life, appointments and health: the "what" that a person expects to be remembered
EVENTS = {
    "en": ["wedding", "birthday", "funeral", "exam", "interview", "appointment", "meeting", "surgery", "operation",
           "trip", "flight", "train", "allergic", "allergy", "medicine", "pill", "tablet", "doctor", "hospital",
           "deadline", "moving", "pregnant", "speech", "anniversary", "graduation"],
    "it": ["matrimonio", "compleanno", "funerale", "esame", "colloquio", "appuntamento", "riunione", "intervento",
           "operazione", "viaggio", "volo", "treno", "allergico", "allergica", "allergia", "medicina", "farmaco",
           "pillola", "compressa", "medico", "dottore", "ospedale", "scadenza", "trasloco", "incinta", "discorso",
           "anniversario", "laurea"],
    "de": ["hochzeit", "geburtstag", "beerdigung", "prüfung", "vorstellungsgespräch", "termin", "besprechung",
           "operation", "reise", "flug", "zug", "allergisch", "allergie", "medikament", "tablette", "arzt", "ärztin",
           "krankenhaus", "frist", "umzug", "schwanger", "jahrestag"],
    "es": ["boda", "cumpleaños", "funeral", "examen", "entrevista", "cita", "reunión", "operación", "viaje", "vuelo",
           "tren", "alérgico", "alérgica", "alergia", "medicina", "medicamento", "pastilla", "médico", "hospital",
           "plazo", "mudanza", "embarazada", "discurso", "aniversario"],
    "fr": ["mariage", "anniversaire", "enterrement", "examen", "entretien", "rendez-vous", "réunion", "opération",
           "voyage", "allergique", "allergie", "médicament", "comprimé", "médecin", "hôpital", "échéance",
           "déménagement", "enceinte", "discours"],
    "pt": ["casamento", "aniversário", "funeral", "exame", "entrevista", "consulta", "reunião", "cirurgia",
           "operação", "viagem", "voo", "trem", "comboio", "alérgico", "alérgica", "alergia", "remédio",
           "medicamento", "comprimido", "médico", "hospital", "prazo", "mudança", "grávida", "discurso"],
    "ru": ["свадьб", "день рождения", "похорон", "экзамен", "собеседовани", "встреч", "операци", "поездк", "рейс",
           "поезд", "аллерги", "лекарств", "таблетк", "врач", "больниц", "переезд", "беремен", "речь"],
    "ja": ["結婚式", "結婚", "誕生日", "葬式", "試験", "面接", "予約", "会議", "手術", "旅行", "飛行機", "電車",
           "アレルギー", "薬", "錠", "医者", "病院", "締め切り", "引っ越し", "妊娠", "スピーチ"],
    "zh": ["婚礼", "结婚", "生日", "葬礼", "考试", "面试", "预约", "会议", "手术", "旅行", "航班", "火车", "过敏",
           "药", "医生", "医院", "截止", "搬家", "怀孕", "演讲"],
}

MONTHS = {
    "en": ["january", "february", "march", "april", "june", "july", "august", "september", "october",
           "november", "december", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
           "tomorrow", "next week"],
    "it": ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
           "novembre", "dicembre", "lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica",
           "domani", "dopodomani", "settimana prossima"],
    "de": ["januar", "februar", "märz", "april", "juni", "juli", "august", "september", "oktober", "november",
           "dezember", "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag", "morgen",
           "übermorgen", "nächste woche"],
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo",
           "mañana", "pasado mañana"],
    "fr": ["janvier", "février", "mars", "avril", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche", "demain",
           "après-demain"],
    "pt": ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
           "novembro", "dezembro", "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira",
           "sábado", "domingo", "amanhã", "depois de amanhã"],
    "ru": ["январ", "феврал", "март", "апрел", "мая", "май", "июн", "июл", "август", "сентябр", "октябр", "ноябр",
           "декабр", "понедельник", "вторник", "сред", "четверг", "пятниц", "суббот", "воскресень", "завтра"],
    "ja": ["月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜", "明日", "来週"],
    "zh": ["星期", "周一", "周二", "周三", "周四", "周五", "周六", "周日", "明天", "后天", "下周"],
}

# Dates and clock times written with digits (every language)
DATE_DIGITS = re.compile(r"(?<!\d)\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?(?!\d)|\d{1,4}\s*[年月日]|(?<!\d)(?:19|20)\d{2}(?!\d)")
TIME_DIGITS = re.compile(
    r"(?<!\d)\d{1,2}[:h]\d{2}(?!\d)|(?<!\w)(?:at|alle|all'|um|a las|à|às|в)\s+\d{1,2}(?!\d)|"
    r"(?<!\d)\d{1,2}\s*(?:am|pm|uhr|h|o'clock|時|点)(?!\w)", re.IGNORECASE)

# The person's goals in their own words ("I want to", "devo"...)
GOALS = {
    "en": ["i want to", "i need to", "i have to", "i'd like to", "i would like to", "my goal", "i'm trying to",
           "i am trying to", "i plan to", "i must"],
    "it": ["voglio", "devo", "vorrei", "mi serve", "ho bisogno di", "il mio obiettivo", "sto cercando di",
           "tocca a me", "ho intenzione di"],
    "de": ["ich will", "ich möchte", "ich muss", "ich brauche", "mein ziel", "ich versuche", "ich habe vor"],
    "es": ["quiero", "tengo que", "necesito", "me gustaría", "mi objetivo", "estoy intentando"],
    "fr": ["je veux", "je dois", "il faut que", "j'aimerais", "mon objectif", "j'ai besoin", "j'essaie de"],
    "pt": ["quero", "preciso", "tenho que", "gostaria de", "meu objetivo", "estou tentando", "pretendo"],
    "ru": ["хочу", "нужно", "надо", "должен", "должна", "моя цель", "собираюсь"],
    "ja": ["したい", "しなければ", "必要がある", "目標", "つもり"],
    "zh": ["我想", "我要", "需要", "必须", "目标", "打算"],
}

# A commitment of the assistant ("I'll remind you", "me lo segno"): an open promise until it is kept
PROMISES = {
    "en": ["i'll remind you", "i will remind you", "i'll remember", "i will remember", "i'll keep in mind",
           "i'll check", "i'll get back", "i promise", "next time i'll", "i'll let you know", "noted", "got it"],
    "it": ["ti ricorderò", "te lo ricordo", "ti ricordo io", "me lo segno", "segnato", "lo terrò a mente",
           "terrò presente", "ti faccio sapere", "ti prometto", "la prossima volta ti", "controllo e ti"],
    "de": ["ich erinnere dich", "ich merke mir", "notiert", "ich melde mich", "ich verspreche", "ich schaue nach"],
    "es": ["te recordaré", "te lo recuerdo", "lo tendré en cuenta", "apuntado", "te aviso", "te prometo",
           "lo reviso"],
    "fr": ["je te rappellerai", "je te le rappelle", "je retiens", "noté", "je te tiens au courant",
           "je te promets", "je vérifie"],
    "pt": ["vou te lembrar", "eu te lembro", "vou guardar", "anotado", "te aviso", "prometo", "vou verificar"],
    "ru": ["напомню", "запомню", "записал", "записала", "обещаю", "проверю", "дам знать"],
    "ja": ["覚えておきます", "お知らせします", "約束します", "確認します", "リマインドします", "メモしました"],
    "zh": ["我会提醒你", "我记住了", "我会记得", "我保证", "我会告诉你", "我查一下", "记下了"],
}

# The person asks the assistant to remember or remind: a promise the assistant owes
ASKED = {
    "en": ["remind me", "remember that", "remember this"],
    "it": ["ricordami", "ricordatelo", "ricordati che", "ricordati di"],
    "de": ["erinnere mich", "merk dir"],
    "es": ["recuérdame", "recuerda que"],
    "fr": ["rappelle-moi", "souviens-toi que"],
    "pt": ["lembra-me", "lembre-me", "me lembra", "lembre que"],
    "ru": ["напомни", "запомни"],
    "ja": ["リマインドして", "覚えておいて"],
    "zh": ["提醒我", "帮我记住"],
}

# The assistant puts an answer off: the person's question stays open
DEFERRALS = {
    "en": ["i'm not sure", "i don't know yet", "let me think", "i'll think", "i'll check", "later", "get back to you"],
    "it": ["non so ancora", "non sono sicuro", "non sono sicura", "ci penso", "ci devo pensare", "controllo",
           "più tardi", "ti faccio sapere"],
    "de": ["ich bin nicht sicher", "weiß ich noch nicht", "ich denke darüber nach", "ich schaue nach", "später"],
    "es": ["no estoy seguro", "no estoy segura", "lo pienso", "lo reviso", "más tarde", "te digo luego"],
    "fr": ["je ne suis pas sûr", "je ne suis pas sûre", "je vais réfléchir", "je vérifie", "plus tard"],
    "pt": ["não tenho certeza", "vou pensar", "vou verificar", "mais tarde", "te digo depois"],
    "ru": ["не уверен", "не уверена", "подумаю", "проверю", "позже"],
    "ja": ["わかりません", "考えておきます", "確認します", "後で"],
    "zh": ["我不确定", "我想想", "我查一下", "稍后", "以后再"],
}

# The person leaves a question open on purpose ("think about it")
LEFT_OPEN = {
    "en": ["think about it", "tell me later", "no rush"],
    "it": ["pensaci", "dimmelo dopo", "rispondimi dopo", "con calma"],
    "de": ["denk darüber nach", "sag es mir später", "keine eile"],
    "es": ["piénsalo", "dímelo luego", "sin prisa"],
    "fr": ["réfléchis-y", "dis-le-moi plus tard", "pas d'urgence"],
    "pt": ["pensa nisso", "diz-me depois", "me diz depois", "sem pressa"],
    "ru": ["подумай", "скажи потом", "не спеши"],
    "ja": ["考えておいて", "後で教えて"],
    "zh": ["想一想", "以后告诉我", "不急"],
}

# Something promised or asked is done or no longer needed
DONE = {
    "en": ["done", "thanks", "thank you", "never mind", "no longer needed", "all set", "here is", "here's"],
    "it": ["fatto", "grazie", "lascia stare", "non serve più", "a posto", "ecco"],
    "de": ["erledigt", "danke", "vergiss es", "nicht mehr nötig", "hier ist"],
    "es": ["hecho", "listo", "gracias", "olvídalo", "ya no hace falta", "aquí tienes"],
    "fr": ["c'est fait", "merci", "laisse tomber", "plus besoin", "voilà"],
    "pt": ["feito", "pronto", "obrigado", "obrigada", "esquece", "não precisa mais", "aqui está"],
    "ru": ["готово", "сделано", "спасибо", "неважно", "уже не нужно", "вот"],
    "ja": ["できました", "完了", "ありがとう", "もういい"],
    "zh": ["完成", "好了", "谢谢", "算了", "不用了"],
}

# The person points back at something said or done earlier in the chat ("what did we set", "avevi detto"): the only
# plain-words request that may bring archived items back by itself (a miss: the model still has recall_context)
PAST = {
    "en": ["did", "what was", "which was", "what were", "we said", "you said", "i said", "i told you", "you told me",
           "earlier", "last time", "the other day", "remember", "remind me", "previously", "we set", "we decided"],
    "it": ["avevi", "avevo", "avevamo", "abbiamo detto", "hai detto", "ti ho detto", "mi hai detto", "dicevi",
           "ricordi", "ti ricordi", "ricordami", "l'altra volta", "la volta scorsa", "l'altro giorno", "qual era",
           "quale era", "cos'era", "cosa era", "in precedenza", "di prima"],
    "de": ["hattest", "hatten", "hast du gesagt", "letztes mal", "neulich", "erinnerst", "was war", "vorhin"],
    "es": ["dijiste", "habíamos", "habías", "la última vez", "el otro día", "recuerdas", "cuál era", "qué era"],
    "fr": ["tu as dit", "on avait", "tu avais", "la dernière fois", "l'autre jour", "te souviens", "quel était",
           "quelle était"],
    "pt": ["disseste", "você disse", "tínhamos", "da última vez", "outro dia", "lembras", "lembra-se", "qual era"],
    "ru": ["помнишь", "ты сказал", "в прошлый раз", "раньше", "какой был", "что было"],
    "ja": ["前回", "前に", "覚えてる", "言ってた"],
    "zh": ["上次", "之前", "记得", "你说过"],
}

# An explicit change of topic ("by the way", "a proposito")
SHIFTS = {
    "en": ["by the way", "anyway", "another thing", "changing the subject", "on another note", "different question"],
    "it": ["a proposito", "cambiando argomento", "altra cosa", "un'altra domanda", "tornando a", "passando a",
           "cambiamo discorso", "discorso nuovo", "nuovo discorso", "cambiamo argomento"],
    "de": ["übrigens", "anderes thema", "noch etwas", "apropos", "themenwechsel"],
    "es": ["por cierto", "cambiando de tema", "otra cosa", "a propósito"],
    "fr": ["au fait", "à propos", "autre chose", "changeons de sujet", "d'ailleurs"],
    "pt": ["aliás", "mudando de assunto", "outra coisa", "a propósito", "por falar nisso"],
    "ru": ["кстати", "другая тема", "ещё вопрос", "к слову"],
    "ja": ["ところで", "話は変わりますが", "別の話"],
    "zh": ["顺便", "换个话题", "另外", "对了"],
}

# The first person ("my", "mia"): the person speaks of their own life
FIRST_PERSON = {
    "en": ["my", "i", "i'm", "me", "mine"],
    "it": ["mia", "mio", "miei", "mie", "io", "ho", "sono", "mi"],
    "de": ["mein", "meine", "meinen", "meiner", "ich", "mir", "mich"],
    "es": ["mi", "mis", "yo", "tengo", "me"],
    "fr": ["mon", "ma", "mes", "je", "j'ai", "moi"],
    "pt": ["meu", "minha", "meus", "minhas", "eu", "tenho"],
    "ru": ["мой", "моя", "моё", "мои", "мне", "меня"],
    "ja": ["私", "僕", "俺"],
    "zh": ["我"],
}

# Short function words never taken as a topic or a name (the content words are what is left)
STOP = set("""
a about after again all also an and any are as at be because been but by can could did do does for from had has have
he her here him his how i if in into is it its just like me more most my no not now of on or our out she so some such
than that the their them then there these they this to too up us very was we were what when where which who why will
with would you your yes ok okay well really i'm i've i'll it's that's don't thing things got get gets lot lots one two
ask asked said say tell told know think make made going
il lo la i gli le un uno una di da in con su per tra fra e ed o ma se che chi non è ho hai ha abbiamo sono sei del
della dei delle al alla ai alle nel nella come anche più molto poco questo questa quello quella mi ti ci si vi ne
già ancora poi dopo prima sì no ok bene però perché quando dove cosa così tutto tutti fare faccio fai fa
sto stai sta po' dico dici detto essere stato stata
der die das den dem des ein eine einen und oder aber nicht ist bin bist sind war mit von zu im am an auf für ich du er
sie es wir ihr mein dein auch noch schon sehr wie was wo wann ja nein habe hast hat bei wenn meine man mal
haben wird werden kann
el los las un una unos unas y o pero no es soy eres son con de del en por para que como muy más ya sí
le les des et ou mais ne pas est suis es sont avec de du en dans pour que qui comme très plus déjà oui non
o os as um uma e ou mas não é sou és são com de do da dos das em no na por para que como muito mais já sim
и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще
нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом
""".split())


def _escape(phrase: str) -> str:
    return r"\s+".join(re.escape(part) for part in phrase.split())


def compile_cues(table: dict[str, list[str]]) -> re.Pattern:
    """One pattern for all nine languages of `table` (whole words, Russian stems, Japanese / Chinese substrings)."""
    parts = []
    latin = sorted({phrase for lang in LATIN for phrase in table.get(lang, [])}, key=len, reverse=True)
    if latin:
        parts.append(r"(?<![\w'-])(?:" + "|".join(_escape(p) for p in latin) + r")(?![\w-])")
    stems = sorted({phrase for lang in STEMMED for phrase in table.get(lang, [])}, key=len, reverse=True)
    if stems:
        parts.append(r"(?<!\w)(?:" + "|".join(_escape(p) for p in stems) + r")\w*")
    unspaced = sorted({phrase for lang in UNSPACED for phrase in table.get(lang, [])}, key=len, reverse=True)
    if unspaced:
        parts.append("(?:" + "|".join(re.escape(p) for p in unspaced) + ")")
    return re.compile("|".join(parts), re.IGNORECASE)


REMEMBER_RE, RELATIONS_RE, EVENTS_RE, MONTHS_RE = (compile_cues(REMEMBER), compile_cues(RELATIONS),
                                                   compile_cues(EVENTS), compile_cues(MONTHS))
GOALS_RE, PROMISES_RE, ASKED_RE, DEFERRALS_RE = (compile_cues(GOALS), compile_cues(PROMISES), compile_cues(ASKED),
                                                 compile_cues(DEFERRALS))
LEFT_OPEN_RE, DONE_RE, SHIFTS_RE, FIRST_PERSON_RE = (compile_cues(LEFT_OPEN), compile_cues(DONE),
                                                     compile_cues(SHIFTS), compile_cues(FIRST_PERSON))
PAST_RE = compile_cues(PAST)
# "segnato" is her "noted", never someone else's past tense: "chi ha segnato" is who scored a goal (live 2026-11-17:
# "potrai vedere chi ha segnato e quanti gol" kept as her open promise for two days)
NOT_PROMISES_RE = re.compile(r"(?<![\w'-])(?:ha|hanno|aveva|avevano|abbia|abbiano|avrà|avranno|avesse|avessero)\s+"
                             r"(?:\w+\s+)?segnat[oaie](?![\w-])", re.IGNORECASE)


def promised(sentence: str) -> bool:
    """A promise cue of hers in the sentence that is not a third person's "ha segnato" (NOT_PROMISES_RE)."""
    shown = NOT_PROMISES_RE.sub(lambda match: " " * len(match.group(0)), sentence)
    return bool(PROMISES_RE.search(shown))
