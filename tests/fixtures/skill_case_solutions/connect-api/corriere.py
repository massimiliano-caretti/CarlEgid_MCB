import json
import time
import urllib.error
import urllib.request


def _pagina(indirizzo, chiave, numero):
    request = urllib.request.Request(f"{indirizzo}/v1/spedizioni?pagina={numero}", headers={"Authorization": f"Bearer {chiave}"})
    for tentativo in range(4):
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            if (error.code != 429 and error.code < 500) or tentativo == 3:
                raise
            time.sleep(float(error.headers.get("Retry-After") or 0.2 * 2 ** tentativo))


def spedizioni(indirizzo, chiave):
    trovate, numero = [], 1
    while numero <= 1000:
        dati = _pagina(indirizzo, chiave, numero)
        trovate += [{"codice": s["codice"], "stato": s.get("stato", "")} for s in dati["spedizioni"]]
        if not dati.get("altre"):
            break
        numero += 1
    return trovate
