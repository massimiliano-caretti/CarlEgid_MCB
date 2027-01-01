from decimal import Decimal

from spese.estratto import leggi, totali_per_categoria


def test_leggi_e_totali(tmp_path):
    path = tmp_path / "e.csv"
    path.write_text("data;descrizione;importo\n02/01/2026;COOP FIRENZE;-45,20\n05/01/2026;ENEL ENERGIA;-80,00\n"
                    "07/01/2026;Rimborso;15,00\n", encoding="utf-8")
    movimenti = leggi(path)
    assert [m.categoria for m in movimenti] == ["spesa", "casa", "altro"]
    assert totali_per_categoria(movimenti) == {"altro": Decimal("15.00"), "casa": Decimal("-80.00"),
                                               "spesa": Decimal("-45.20")}
