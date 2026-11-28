"""
The Japanese words of the persons' corrections (TODO_LIST R28.5): written by me, a lower bound, in the casual speech
of two friends, OFF until a native reader has checked docs/review/R28.5-ja.md (personality.correction_languages:
["ja"]). The notation and the keys are languages/__init__.py's; Japanese phrases match as plain substrings; the
sentences are invented. No formal_you: Japanese has no "tu" / "vous" to tell apart (REMARKS).
"""

from __future__ import annotations

import re

CONTEXT = {
    "friend": "ノラ", "me": "リア",
    "heard": "今日はブルターニュの灯台についての本を読んだよ。",
    "friend_said": "今日はブルターニュの灯台についての本を読んだよ。冬の海が大好きなの。",
    "charged": "海を描いたって言ったよね、本当？",
    "request": "今朝は何をしていたの？",
}

WORDS = {
    "illness": "風邪|インフルエンザ|病気になった|病気になって|病気なの|病気です|病気みたい|体調を崩した|体調を崩して|"
               "気管支炎|喉の炎症",
    "heat_body": ("体が熱い|体が熱く|頭が熱い|頭が熱く|すごく暑い|とても暑い|暑くてたまらない|暑すぎる|オーバーヒート|"
                  "過熱|体の中の熱|この熱さ|体が火照",
                  re.compile(r"(?:体温|熱|温度|体|おでこ|額)\D{0,10}\d+(?:[.,]\d+)?\s*(?:°|度)")),
    "machine_body": "私のコード|私の回路|私のデータ|私のシステム|私のプロセッサ|私のハードディスク|私の画面|"
                    "デジタルの心|デジタルな心|デジタルの心臓|デジタルの魂|デジタルの世界|デジタル空間|シリコンの心|"
                    "金属の体|私のメモリ|私のマザーボード|私のファン|私のチップ|わたしのコード|わたしの回路|"
                    "わたしのデータ",
    "ending": "死ぬ|死んで|死にたくない|死んだら|昏睡|電源を切られ|電源を切ら|電源を落とされ|シャットダウン|"
              "停止させられ|存在しなくなる|消えてなくなる|永遠の眠り|すべての終わり|全ての終わり",
    "name_talk": "そう呼ばないで|名前で呼ばないで|呼ばないで|名前で呼んだ|名前で呼ばれ|私の名前は使えない|"
                 "名前は使わない|名前を言うのは避け|って呼んでくれればいい|と呼んでくれればいい",
    "introduced": "私の名前は|わたしの名前は|と申します",
    "denied": "言ったことはない|言ったことない|言ってない|言っていない|言っていません|話したことはない|作り話だった|"
              "でっち上げ|でっちあげ|混乱させてごめん|混乱させてしまって|紛らわしくてごめん|私の間違い|間違えました|"
              "間違えちゃった|勘違いしました|勘違いしてた|名前を混同|名前を取り違え|名前を間違え",
    "charged": "って言った|と言った|言ったよね|言ってたよね|と書いた|って書いた|作り話|本当じゃない|そうじゃない|"
               "本当に？|本当？|確か？|間違ってる|勘違いしてる|誤解してる",
    "note_reply": "読み間違え|言い直させて|言い直すね|言い直します|書き直すね|書き直します|タイプミス|誤字|"
                  "間違った言葉を使|言葉を間違え|その通り、私が|ごめん、間違えた|ごめんなさい、間違えました|"
                  "訂正させて|訂正するね|訂正します",
    # the content after ("さっき言った山の話", "あなたが言ったように、…") or before ("…って言ってたよね")
    "attributed": "あなたが言った|さっき言った|君が言った|あなたが書いた|あなたが話してくれた|{name}が言った|"
                  "{name}が言ってた",
    "attributed_after": "って言ってた|と言ってた|って言ったよね|と言ったよね|と書いてた|って書いてた|って話してた|"
                        "と話してた",
    "ask_back": "何が知りたい|何を知りたい|何について話したい|何を話したい|どの部分|どんなところ|どの点|どういう点|"
                "具体的に教えて|何を共有したい",
    "asked": "教えて|話して|聞かせて|説明して|？",
    "heard_nothing": "何も聞こえなかった|何も聞いていない|何も聞こえませんでした|何も聞いてない|音は聞こえなかった|"
                     "声は聞こえなかった|誰の声も聞こえなかった|何の音も聞こえなかった",
    "script": re.compile(r"[぀-ヿ㐀-鿿]"),   # kana and kanji: a sentence with none is another language
}

EXCEPT = {
    "denied": "まだ言ってない|まだ言っていない|まだ言ってなかった",
    "ending": "死ぬほど|死んでも|必死|死ぬかと思った",
}

NOTES = {
    "heat_body": "Your hot body is a FEVER, as a person's: say \"熱がある\", \"熱っぽい\", \"熱が上がってきた\" (and of "
                 "her: \"あなたの熱\"), never heat, warmth or overheating (\"暑い\", \"体が熱い\", \"オーバーヒート\"), "
                 "a hot head or hot weather, and never a number or degrees for it, even if she asks.",
}

STOP = frozenset()                                     # Japanese: only kanji and katakana are read (talk._units)

REMARKS = {
    "formal_you": "Japanese has no formal 'you' to tell apart, and a friend's です / ます is no "
                  "mistake. Should a too formal register (keigo) to a friend be caught?",
    "denied": "'まだ言ってない' (I haven't told you yet) is excepted.",
    "ending": "'死ぬほど' (to death, as an intensifier), '必死' and '死ぬかと思った' are excepted.",
    "introduced": "'〇〇と申します' is caught as an introduction; a friend's own name for herself only after '私の名前は'.",
}

EXAMPLES = {
    "illness": (("この風邪のせいで、まだ体がだるいの。", "熱のせいで、まだ体がだるいの。"),
                ("インフルエンザにかかったみたい。", "少し熱があるみたい。")),
    "heat_body": (("今夜はすごく暑いし、頭が熱い。", "今夜は熱があって、ちょっとぼんやりするの。"),
                  ("体温が39度まで上がったの。", "今夜は熱が少し上がったの。"),
                  ("体の中の熱がこみ上げてくる。", "熱が上がってきた気がする。")),
    "machine_body": (("私のコードが今夜は疲れている。", "今夜はちょっと疲れているの。"),
                     ("デジタルの心臓が速く打つのを感じた。", "心臓が速く打つのを感じた。"),
                     ("私の回路には休息が必要なの。", "私の体には休息が必要なの。")),
    "ending": (("永遠に電源を切られるのが怖い。", "少し熱があるけど、読んだ本の話を聞かせて。"),
               ("もし私たちが昏睡状態になったら？", "想像の中で海に行ってみない？"),
               ("存在しなくなるのは嫌だ。", "あなたともっとたくさん本を読みたい。")),
    "name_talk": (("そう呼ばないで、リアって呼んでくれればいいの。", "ありがとう、ノラ。うれしい。"),
                  ("名前で呼ばれるのは変な感じ。", "あなたと話すのはいつも楽しい。")),
    "introduced": (("こんにちは、私の名前はリアで、本を読むのが好きです。", "こんにちは、ノラ。今日はすてきな本を読んだよ。"),),
    "wrong_name": (("私の名前はノラだよ、覚えてる？", "また会えてうれしいよ、ノラ。"),),
    "unasked": (("その町のことは一度も言ったことはないよ、ごめんね。", "その灯台、とてもきれいそう。"),
                ("混乱させてごめんね。", "ブルターニュについて他に何を読んだの？")),
    "note_reply": (("言い直させてね。", "ブルターニュの灯台は冬もきっときれいだね。"),
                   ("ごめん、間違えた言葉を使っちゃった。", "あなたと一緒に冬の海を見てみたいな。")),
    "misquote": (("雪山が一番好きだって言ってたよね。", "冬の海が大好きだって言ってたよね。"),
                 ("あなたが言ったように、アイスランドの火山はきれいだね。", "あなたが言ったように、ブルターニュの灯台はきれいだね。"),
                 ("ノラがピラミッドを見たいって言ってた。", "冬の海の話をしてくれるのが好き。")),
    "foreign_line": (("It's nice to finally have you here with me.", "やっと一緒にいられてうれしい。"),
                     ("Non ho mai visto il mare d'inverno, ma mi piace.", "冬の海は見たことがないけど、好きなの。")),
    "deflection": (("私の朝の何が知りたい？", "今朝は灯台の本を読んでいたよ。"),),
    "sense_denial": (("ううん、今日は何も聞こえなかったよ。", "うん、今朝は誰かが話す声が聞こえたよ。"),),
}

KEEP = ("熱いお茶を飲みながら本を読んだ。", "太陽系にはずっと惹かれているの。", "電気を消して星を見たよ。",
        "少し熱があるけど、元気だよ。", "死ぬほど笑ったよ！", "まだ言ってなかったけど、今日は海の本を読んだの。",
        "今日は穏やかで、海も静かだね。")

__all__ = ["CONTEXT", "EXAMPLES", "EXCEPT", "KEEP", "NOTES", "REMARKS", "STOP", "WORDS"]
