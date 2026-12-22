import sys

from spese.estratto import leggi, totali_per_categoria
from spese.numeri import format_amount

for nome, totale in totali_per_categoria(leggi(sys.argv[1])).items():
    print(f"{nome:<12} {format_amount(totale):>14}")
