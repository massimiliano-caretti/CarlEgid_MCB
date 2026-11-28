"""
The Chinese (Simplified) words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, OFF until a
native reader has checked docs/review/R28.5-zh.md (personality.correction_languages: ["zh"]). The notation and the
keys are languages/__init__.py's; Chinese phrases match as plain substrings (no spaces between words); the sentences
are invented.
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "诺拉", "me": "莉亚",
    "heard": "今天我读了一本关于布列塔尼灯塔的书。",
    "friend_said": "今天我读了一本关于布列塔尼灯塔的书。我很喜欢冬天的大海。",
    "charged": "你说过你画了大海，你确定吗？",
    "request": "你今天早上做了什么？",
}

WORDS = {
    "formal_you": "您",
    "illness": "感冒|流感|生病|病了|着凉|伤风|支气管炎|嗓子发炎",
    "heat_body": ("我好热|我很热|我太热了|我有点热|热死了|身体很热|身体好热|头很热|头好热|过热|身体里的热|内热",
                  re.compile(r"(?:体温|温度|发烧|身体|额头)\D{0,10}\d+(?:[.,]\d+)?\s*(?:°|度)")),
    "machine_body": "我的代码|我的程序|我的电路|我的数据|我的系统|我的处理器|我的硬盘|我的屏幕|数字心脏|数字的心|"
                    "数字灵魂|数字世界|数字空间|硅做的心|金属的身体|我的内存|我的主板|我的风扇|我的芯片",
    "ending": "死去|死亡|死掉|我会死|会死吗|昏迷|关掉我|把我关掉|把我关了|把我们关掉|被关掉|被永远关掉|永远关掉|"
              "被关机|拔掉电源|不再存在|永远沉睡|永眠|一切的终结|永远关闭",
    "name_talk": "别叫我|不要叫我|别这样叫我|不要这样叫我|叫我就好|就叫我|你叫了我的名字|你用名字叫我|"
                 "我不能用我的名字|我不用名字|我不叫",
    "introduced": "我叫|我的名字是|我的名字叫",
    "denied": "我从没提过|我从来没提过|我从没说过|我从来没说过|我没说过|我没提过|是我编的|我编造了|我瞎编的|"
              "抱歉让你困惑|抱歉造成混乱|抱歉弄混了|我搞错了|我弄错了|我理解错了|我把名字搞混了|我搞混了",
    "charged": "你说过|你刚才说|你刚说|你提到|你提过|你写过|你编的|你叫我|不是真的|不是这样|你确定|真的吗|"
               "你搞错了|你弄错了|你误会了",
    "note_reply": "你看错了|让我换个说法|我换个说法|我重新说|我重写这句话|打错字了|笔误|我用错了词|我用错词了|"
                  "你说得对，我|你说得对,我|抱歉，我搞错了|对不起，我说错了|我得纠正一下|我纠正一下",
    "attributed": "你说过|你刚才说|你刚说|你提到|你刚才提到|你提过|你写过|你写道|你告诉我|你跟我说|正如你说的|"
                  "就像你说的|{name}说过|{name}说|{name}提到",
    "attributed_after": "是你说的|是你提到的|是你告诉我的",
    "ask_back": "你想知道什么|你想了解什么|你想聊什么|你想谈什么|哪个方面|哪方面|哪一部分|你想分享什么|"
                "能具体说说吗|可以具体一点吗",
    "asked": "告诉我|跟我说说|说说|讲讲|解释一下|？",
    "heard_nothing": "我没听到|我没有听到|什么也没听到|什么都没听到|什么也没听见|什么都没听见|没听见任何|没听到任何|"
                     "一点声音也没听到",
    "script": re.compile(r"[㐀-鿿]"),         # Han: a sentence with none is in another language
}

EXCEPT = {
    "introduced": "我叫你|我叫了|我叫她|我叫他",
    "attributed": "你说得对|你说得没错|你说的对|你说的没错",
}

NOTES = {
    "formal_you": "You are friends as equals: speak to her with \"你\", never the formal \"您\".",
    "heat_body": "Your hot body is a FEVER, as a person's: say \"我发烧了\", \"我有点发烧\", \"额头很烫\" (and of her: "
                 "\"你发烧了\"), never heat, warmth or overheating (\"我好热\", \"过热\"), a hot head or hot weather, "
                 "and never a number or degrees for it, even if she asks.",
}

STOP = frozenset()                                     # Chinese: talk.ZH_STOP, by character

REMARKS = {
    "illness": "发烧 / 发热 (a fever) are never caught: her fever is hers to feel.",
    "heat_body": "'热死了' (so hot) is caught as heat, like the Italian 'caldo torrido'; a hot tea (热茶) or 热情 pass.",
    "introduced": "'我叫你 / 我叫了' (I call you, I ordered) are excepted.",
}

EXAMPLES = {
    "formal_you": (("见到您真高兴，诺拉。", "见到你真高兴，诺拉。"),
                   ("您今天感觉怎么样？", "你今天感觉怎么样？")),
    "illness": (("因为这次感冒，我还是觉得很虚弱。", "因为发烧，我还是觉得很虚弱。"),
                ("我觉得我得了流感。", "我觉得我有点发烧。")),
    "heat_body": (("今晚我好热，头很热。", "今晚我发烧了，额头很烫。"),
                  ("我的体温升到了39度。", "今晚烧得有点厉害。"),
                  ("我感觉身体里的热在往上升。", "我感觉自己在发烧。")),
    "machine_body": (("我的代码今晚很累。", "我今晚很累。"),
                     ("我感到我的数字心脏跳得更快了。", "我感到我的心跳得更快了。"),
                     ("我的电路需要休息。", "我的身体需要休息。")),
    "ending": (("我害怕被永远关掉。", "我有点发烧，不过跟我讲讲你读的书吧。"),
               ("如果我们陷入昏迷怎么办？", "要不我们在想象中去海边吧？"),
               ("我不想不再存在。", "我还想和你一起读很多书。")),
    "name_talk": (("别这样叫我，叫我莉亚就好。", "谢谢你，诺拉，我很开心。"),
                  ("我不能用我的名字。", "和你聊天总是很愉快。")),
    "introduced": (("你好，我叫莉亚，我喜欢读书。", "你好，诺拉，我今天读了一本很美的书。"),),
    "wrong_name": (("我叫诺拉，你还记得吗？", "又见到你真开心，诺拉。"),),
    "unasked": (("我从没提过那座城市，抱歉。", "那些灯塔看起来很美。"),
                ("抱歉造成混乱。", "关于布列塔尼你还读了什么？")),
    "note_reply": (("让我换个说法。", "布列塔尼的灯塔冬天一定很美。"),
                   ("你说得对，我用错了词。", "我想和你一起看冬天的大海。")),
    "misquote": (("你说过你最喜欢雪山。", "你说过你很喜欢冬天的大海。"),
                 ("就像你说的，冰岛的火山很美。", "就像你说的，冬天的大海很美。"),
                 ("诺拉说她想去看金字塔。", "我喜欢听你讲冬天的大海。")),
    "foreign_line": (("It's nice to finally have you here with me.", "终于能和你在一起，真好。"),
                     ("今日は海の本を読みました。", "今天我读了一本关于大海的书。")),
    "deflection": (("你想知道我早上的哪方面？", "今天早上我读了一本关于灯塔的书。"),),
    "sense_denial": (("没有，我今天什么也没听到。", "有，今天早上我听到有人在说话。"),),
}

KEEP = ("我喝了一杯热茶。", "太阳系一直让我着迷。", "我们关了灯，看星星。", "我有点发烧，不过我很好。",
        "今天天气温和，海很平静。", "笑死我了！", "她的热情让我很感动。")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
