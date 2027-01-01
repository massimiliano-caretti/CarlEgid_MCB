"""Reference solutions of the bench's code tasks: proof that every task's tests can be passed (never shown to a
model: the bench's prompts are built from the task file only)."""

REFERENCES = {
    "code.reversible_runs": '''
def encode(s):
    out, i = [], 0
    while i < len(s):
        j = i
        while j < len(s) and s[j] == s[i]:
            j += 1
        out.append(f"{j - i}|{s[i]}")
        i = j
    return "".join(out)


def decode(t):
    out, i = [], 0
    while i < len(t):
        j = t.index("|", i)
        out.append(t[j + 1] * int(t[i:j]))
        i = j + 2
    return "".join(out)
''',
    "code.balance_brackets": '''
from functools import lru_cache


def fix(s):
    pair = {"(": ")", "[": "]"}
    opener = {")": "(", "]": "["}

    @lru_cache(None)
    def f(i, j):
        if i >= j:
            return 0, ""
        cost, text = f(i + 1, j)
        best = (cost + 1, (s[i] + pair[s[i]] if s[i] in pair else opener[s[i]] + s[i]) + text)
        if s[i] in pair:
            for k in range(i + 1, j):
                if s[k] == pair[s[i]]:
                    inner, rest = f(i + 1, k), f(k + 1, j)
                    if inner[0] + rest[0] < best[0]:
                        best = (inner[0] + rest[0], s[i] + inner[1] + s[k] + rest[1])
        return best

    return f(0, len(s))[1]
''',
    "code.fair_split": '''
def split(xs):
    total = sum(xs)
    reach = {0: []}
    for index, x in enumerate(xs):
        for value, chosen in list(reach.items()):
            if value + x not in reach:
                reach[value + x] = chosen + [index]
    best = min(reach, key=lambda value: abs(total - 2 * value))
    chosen = set(reach[best])
    return [x for i, x in enumerate(xs) if i in chosen], [x for i, x in enumerate(xs) if i not in chosen]
''',
    "code.integer_sqrt": '''
def isqrt(n):
    if n < 2:
        return n
    x = 1 << ((n.bit_length() + 1) // 2)
    while True:
        y = (x + n // x) // 2
        if y >= x:
            return x
        x = y
''',
    "code.short_codes": '''
ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


def _base36(number):
    text = ""
    while True:
        number, digit = divmod(number, 36)
        text = ALPHABET[digit] + text
        if number == 0:
            return text


def codes(names):
    found = {}
    for name in names:
        if name not in found:
            found[name] = _base36(len(found))
    return found
''',
    "code.free_slots": '''
def free_slots(busy, day_start, day_end, length):
    free, cursor = [], day_start
    for start, end in sorted(busy):
        if end <= cursor or start >= end:
            continue
        if start > cursor:
            stop = min(start, day_end)
            if stop - cursor >= length:
                free.append((cursor, stop))
        cursor = max(cursor, end)
        if cursor >= day_end:
            break
    if day_end - cursor >= length and cursor < day_end:
        free.append((cursor, day_end))
    return free
''',
}
