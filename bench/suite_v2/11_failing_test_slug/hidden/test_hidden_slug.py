from slugkit import slugify, unique_slug


def test_accented_titles():
    assert slugify("Crème brûlée à la française") == "creme-brulee-a-la-francaise"
    assert slugify("Perché è così") == "perche-e-cosi"
    assert slugify("Ærøskøbing straße") == "aeroskobing-strasse"


def test_more_accents():
    assert slugify("Ça va? Ñandú!") == "ca-va-nandu"
    assert slugify("ÉCOLE Œuvre") == "ecole-oeuvre"
    assert slugify("Łódź Kraków") == "lodz-krakow"
    assert unique_slug("Città", {"citta"}) == "citta-2"
