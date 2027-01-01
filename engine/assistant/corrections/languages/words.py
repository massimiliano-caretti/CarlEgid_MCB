"""
The words that tell an ask-back in the other interface languages (agent.answer_deflection_check; Italian and English are
in engine/agents/loop/deflection.py), a lower bound, each language OFF until a native reader has checked it
(agent.correction_languages). The notation is phrases.py's.

  asked      a direct request without a question mark ("tell me...")
  ask_back   the answer asks the user what they want instead of answering
"""

from __future__ import annotations

WORDS = {
    "fr": {
        "asked": "dis-moi|raconte-moi|parle-moi|explique-moi",
        "ask_back": "dis-moi ce que|dis-moi ce qui|dis-moi quel|dis-moi quelle|qu'aimerais-tu savoir|"
                    "que voudrais-tu savoir|qu'est-ce que tu aimerais savoir|qu'est-ce que tu voudrais savoir|"
                    "de quoi aimerais-tu parler|de quoi voudrais-tu parler|quel aspect|quels aspects|quelle partie|"
                    "que souhaites-tu partager|qu'aimerais-tu partager|pourrais-tu préciser|peux-tu préciser",
    },
    "es": {
        "asked": "dime|cuéntame|háblame|explícame",
        "ask_back": "dime qué|dime cuál|dime de qué|qué te gustaría saber|qué quieres saber|"
                    "qué te gustaría compartir|de qué te gustaría hablar|de qué quieres hablar|qué aspecto|"
                    "qué aspectos|qué parte|podrías precisar|puedes precisar|podrías decirme qué|hazme saber qué",
    },
    "de": {
        "asked": "sag mir|erzähl mir|erzähle mir|erklär mir|erkläre mir",
        "ask_back": "sag mir, was|sag mir was|sag mir, welche|was möchtest du wissen|was willst du wissen|"
                    "worüber möchtest du sprechen|worüber willst du reden|welcher aspekt|welchen aspekt|"
                    "welche aspekte|welcher teil|welchen teil|was möchtest du teilen|kannst du das präzisieren|"
                    "könntest du das präzisieren|lass mich wissen, was",
    },
    "pt": {
        "asked": "diz-me|diga-me|conta-me|me conta|me conte|fala-me|me fala|explica-me|me explica",
        "ask_back": "diz-me o que|diga-me o que|me diz o que|me diga o que|o que gostarias de saber|"
                    "o que você gostaria de saber|o que queres saber|o que você quer saber|"
                    "sobre o que gostarias de falar|sobre o que você gostaria de falar|que aspeto|que aspecto|"
                    "quais aspetos|quais aspectos|que parte|podes especificar|pode especificar|"
                    "o que gostarias de partilhar|o que você gostaria de compartilhar",
    },
    "ru": {
        "asked": "скажи|расскажи|объясни|поговори со мной",
        "ask_back": "скажи, что|скажи мне, что|скажи, о чём|скажи, о чем|что ты хотела бы узнать|"
                    "что ты хотел бы узнать|что ты хочешь узнать|о чём ты хотела бы поговорить|"
                    "о чем ты хотела бы поговорить|о чём ты хочешь поговорить|о чем ты хочешь поговорить|"
                    "какой аспект|какие аспекты|какую часть|можешь уточнить|не могла бы ты уточнить|"
                    "чем ты хотела бы поделиться",
    },
    "zh": {
        "asked": "告诉我|跟我说说|说说|讲讲|解释一下|？",
        "ask_back": "你想知道什么|你想了解什么|你想聊什么|你想谈什么|哪个方面|哪方面|哪一部分|你想分享什么|能具体说说吗|可以具体一点吗",
    },
    "ja": {
        "asked": "教えて|話して|聞かせて|説明して|？",
        "ask_back": "何が知りたい|何を知りたい|何について話したい|何を話したい|どの部分|どんなところ|どの点|どういう点|具体的に教えて|何を共有したい",
    },
}

__all__ = ["WORDS"]
