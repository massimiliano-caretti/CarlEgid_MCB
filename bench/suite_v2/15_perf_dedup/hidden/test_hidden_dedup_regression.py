import random

from dedup.matching import find_duplicates, same_customer, unique_records


def _brute_pairs(records):
    return [(i, j) for i in range(len(records)) for j in range(i + 1, len(records)) if same_customer(records[i], records[j])]


def _brute_unique(records):
    from dedup.normalize import normalize_email
    seen, out = set(), []
    for r in records:
        key = normalize_email(r.get("email"))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(r)
    return out


def _records(seed, n):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        p = rng.randrange(n // 3 + 1)
        out.append({"email": rng.choice([f"u{p}@x.it", f"U{p}+a@X.it", "", None, "bad-email"]),
                    "phone": rng.choice([f"0039 33{p:08d}", f"33{p:08d}", "", None, "12"])})
    return out


def test_same_results_as_brute_force():
    for seed in range(5):
        records = _records(seed, 300)
        assert find_duplicates(records) == _brute_pairs(records)
        assert unique_records(records) == _brute_unique(records)


def test_edge_cases():
    assert find_duplicates([]) == []
    assert unique_records([]) == []
    assert find_duplicates([{"email": "", "phone": ""}, {"email": "", "phone": ""}]) == []
    mixed = [{"email": "a@b.it"}, {"phone": "333 1234567"}, {"email": "A@B.IT", "phone": "3331234567"}]
    assert find_duplicates(mixed) == [(0, 2), (1, 2)]
