"""
Model router: chooses the right "brain" for every request when
the user uses the "auto" model (the default).

  fast   (e.g. qwen3.5:4b)      small talk, simple questions, a single action;
                                it sees images and answers at once
  agent  (e.g. qwen3-coder:30b) multi-step tasks: code, documents, research,
                                files, data analysis, automations; slower to start
                                but much more reliable in using the tools

Decision in three levels:
  1. quick rules (keywords, non-image attachments, length)
  2. continuity: a short follow-up of a task already given to the agent stays with the agent
  3. in doubtful cases, micro-classification with the fast model (one letter: A/B),
     but only if the fast model can run without evicting the loaded model
     (engine/llm/residency/residency.py); otherwise the model already loaded is kept
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from engine.core.i18n import mark
from engine.llm.backends.ollama_client import OllamaClient

logger = logging.getLogger(__name__)

AUTO_MODEL = "auto"

# The three patterns below are multilingual user-input data: they recognise what users type (Italian and English).
# Keep the Italian words; add the words of other languages next to them.

# Typical verbs/objects of complex tasks
COMPLEX_PATTERNS = re.compile(
    # Italian
    r"\b(scriv\w* (un|uno|una|il|lo|la|del|dello|della)? ?(codice|programma|script|funzione|classe|app|applicazione|sito)|"
    r"programm\w+|implement\w+|debug\w*|refactor\w*|correggi\w* (il|lo|questo)? ?codice|"
    r"crea\w* (un|una)? ?(documento|pdf|presentazion\w*|slide|libro|report|relazion\w*|foglio|excel|tabella|grafic\w*|progetto)|"
    r"analizz\w+|elabora\w*|confront\w+|ricerca approfondita|cerca\w* (e|poi)|document\w+ su|"
    r"scaric\w+|install\w+|estra\w+|converti\w*|automatizz\w+|"
    # English
    r"writ\w+ (a|an|the|some)? ?(code|program|script|function|class|app|application|website|site)|"
    r"implement|(fix|correct)\w* (the|this|my)? ?(code|bug)|"
    r"(creat|mak|generat|prepar|draft)\w* (a|an|the)? ?(document|pdf|presentation|slides?|book|report|spreadsheet|sheet|excel|"
    r"table|chart|graph|plot|project)|"
    r"analy[sz]\w+|process\w* (the|this|these|my)? ?(data|files?)|"
    r"compar(e (the|these|those|this|them|both|two|my)|e \w+ (and|with|to|against)|ing|isons?)|search\w* (and|then)|read up on|"
    r"download\w*|install|extract\w*|convert\w*|automat(e\w*|ion|ing)|"
    # File formats and expressions used in both languages
    r"latex|docx|pptx|xlsx|csv|dataset|fastq|h5ad|matlab|\.py\b|\.r\b|"
    r"step by step|passo passo|write (a|the) (code|program|script)|build|analy[sz]e|research)\b",
    re.IGNORECASE,
)
# Greetings, thanks and small talk
SIMPLE_PATTERNS = re.compile(
    r"^\s*(ciao|salve|buongiorno|buonasera|grazie|ok|va bene|perfetto|chi sei|come stai|che ore|che giorno|"
    r"hello|hi|hey|good morning|good afternoon|good evening|thanks|thank you|all right|alright|perfect|"
    r"who are you|how are you|what time|what day)\b",
    re.IGNORECASE,
)
# Short confirmations that continue the task in progress
FOLLOW_UP_PATTERN = re.compile(
    r"^\s*(s[iì]|ok|vai|continua|procedi|fallo|esatto|giusto|certo|perfetto|anche|"
    r"yes|yep|yeah|go on|go ahead|continue|proceed|do it|exactly|right|correct|sure|perfect|also)\b",
    re.IGNORECASE,
)
NON_IMAGE_FILE_KINDS = {"file", "text", "audio", "video"}
REASON_CODING = mark("coding task")      # router.coding_to_agent_model (engine/agents/chat/preparation.py)
SHORT_MESSAGE_WORDS = 12
LONG_MESSAGE_WORDS = 60

CLASSIFIER_PROMPT = """Classify the user's request to choose the model.
A = conversation, knowledge question, explanation, advice, or ONE single simple action
    (e.g. generating an image, looking up a piece of information, telling the time, opening a link).
B = task that requires SEVERAL STEPS or precision: writing/running code, creating documents or files,
    in-depth research across several sources, analysing data or files, automations, work on the computer.
Answer with ONE SINGLE letter: A or B.

Request: {message}"""


@dataclass
class RoutingDecision:
    model: str
    reason: str          # shown to the user in the status line: a constant label created with mark()


class ModelRouter:
    def __init__(self, client: OllamaClient, fast_model: str, agent_model: str):
        self._client = client
        self.fast_model = fast_model
        self.agent_model = agent_model
        self.residency = None          # ResidencyPolicy (set by the services); None = always classify

    async def choose(self, message: str, attachments: list[dict], previous_model: str | None,
                     available: set[str]) -> RoutingDecision:
        """Chooses the model for the request; falls back to the fast model if the agent model is not installed."""
        if self.agent_model not in available:
            return RoutingDecision(self.fast_model, mark("agent model not installed"))
        if self.fast_model not in available:
            return RoutingDecision(self.agent_model, mark("fast model not installed"))

        text = (message or "").strip()
        words = len(text.split())
        if any(att.get("kind") in NON_IMAGE_FILE_KINDS for att in attachments or []):
            return RoutingDecision(self.agent_model, mark("attached files to process"))
        if previous_model == self.agent_model and (words <= SHORT_MESSAGE_WORDS or FOLLOW_UP_PATTERN.match(text)):
            return RoutingDecision(self.agent_model, mark("follow-up of a task in progress"))
        if COMPLEX_PATTERNS.search(text):
            return RoutingDecision(self.agent_model, mark("multi-step task"))
        if SIMPLE_PATTERNS.match(text) or (words <= SHORT_MESSAGE_WORDS and "?" in text):
            return RoutingDecision(self.fast_model, mark("simple request"))
        if words >= LONG_MESSAGE_WORDS:
            return RoutingDecision(self.agent_model, mark("detailed request"))
        if self.residency is not None and not await self.residency.fits_alongside(self.fast_model):
            return await self._keep_resident()
        holds = getattr(self.residency, "holds_chat_cache", None)
        if holds is not None and holds(self.fast_model):
            # D86: a classification prompt would overwrite the cached prompt of the chat on the fast model
            return await self._keep_resident()
        return await self._classify(text)

    async def _keep_resident(self) -> RoutingDecision:
        """Classifying would evict the loaded model (and maybe load another one after it): keep what is loaded."""
        resident = await self.residency.resident_model()
        if resident and resident.name == self.agent_model:
            return RoutingDecision(self.agent_model, mark("model already loaded"))
        return RoutingDecision(self.fast_model, mark("model already loaded"))

    async def _classify(self, text: str) -> RoutingDecision:
        try:
            reply = await self._client.chat(
                self.fast_model, [{"role": "user", "content": CLASSIFIER_PROMPT.format(message=text[:1500])}],
                think=False, options={"temperature": 0, "num_predict": 3},
            )
            answer = (reply.get("content") or "").strip().upper()
        except Exception as exc:
            logger.warning("Classification of the request failed: %s", exc)
            return RoutingDecision(self.fast_model, mark("classification not available"))
        if answer.startswith("B"):
            return RoutingDecision(self.agent_model, mark("judged complex"))
        return RoutingDecision(self.fast_model, mark("judged simple"))
