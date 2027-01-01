from dedup.matching import find_duplicates, unique_records

RECORDS = [
    {"name": "Anna", "email": "Anna.Rossi@gmail.com", "phone": "+39 333 123 4567"},
    {"name": "A. Rossi", "email": "annarossi+shop@googlemail.com", "phone": ""},
    {"name": "Bruno", "email": "bruno@example.com", "phone": "333-1234567"},
    {"name": "Carla", "email": "", "phone": ""},
    {"name": "Dario", "email": "", "phone": ""},
]


def test_find_duplicates():
    assert find_duplicates(RECORDS) == [(0, 1), (0, 2)]


def test_unique_records():
    assert [r["name"] for r in unique_records(RECORDS)] == ["Anna", "Bruno", "Carla", "Dario"]
