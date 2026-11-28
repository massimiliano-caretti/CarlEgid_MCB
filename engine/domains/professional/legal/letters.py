"""
Letters of everyday law drafted from templates, with the provisions they rely on cited in the text.

Templates (the letter texts are Italian legal prose addressed to Italian recipients: they are data, like the
contract patterns; the GDPR ones exist in English too, the regulation applies in every EU country):
  diffida            diffida ad adempiere: performance within a term of at least 15 days, otherwise the contract is
                     terminated by law (art. 1454 c.c.), damages reserved (art. 1453 c.c.)
  messa_in_mora      formal demand for payment: default (art. 1219 c.c.), legal interest (art. 1224 c.c.), it also
                     interrupts the limitation period (art. 2943 c.c.)
  recesso            consumer withdrawal from a distance / off-premises contract within 14 days (art. 52 Codice del
                     consumo), refund within 14 days (art. 56)
  reclamo            complaint to a trader, with the legal guarantee of conformity (art. 128 ss. Codice del consumo)
  gdpr_accesso       access request (art. 15 GDPR), answer within one month (art. 12 par. 3), complaint to the
                     supervisory authority (art. 77)
  gdpr_cancellazione erasure request (art. 17 GDPR), recipients informed (art. 19), one month (art. 12 par. 3)

draft(kind, fields, language) fills the template: every field not given stays as a visible "[DA COMPLETARE: ...]"
/ "[TO BE COMPLETED: ...]" placeholder (never invented), and the checks that the law sets (the diffida's 15 days,
the withdrawal's 14 days from the delivery) are computed and reported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from string import Template

from engine.domains.professional.legal.deadlines import SUBSTANTIVE, compute_deadline, parse_date

KINDS = ("diffida", "messa_in_mora", "recesso", "reclamo", "gdpr_accesso", "gdpr_cancellazione")
MIN_DIFFIDA_DAYS = 15

_HEADER_IT = ("${mittente}\n${indirizzo_mittente}\n\nSpett.le / Egregio\n${destinatario}\n${indirizzo_destinatario}\n\n"
              "${luogo}, ${data}\n\nTrasmessa a mezzo ${mezzo}\n\n")
_HEADER_EN = ("${mittente}\n${indirizzo_mittente}\n\nTo\n${destinatario}\n${indirizzo_destinatario}\n\n"
              "${luogo}, ${data}\n\nSent by ${mezzo}\n\n")
TEMPLATES_IT = {
    "diffida": (
        "Oggetto: diffida ad adempiere ai sensi dell'art. 1454 c.c. — ${contratto}\n\n"
        "Con riferimento a ${contratto}, rilevo che non avete adempiuto alla seguente obbligazione: ${inadempimento}.\n\n"
        "Con la presente Vi diffido ad adempiere entro e non oltre ${termine_giorni} giorni dal ricevimento della "
        "presente, con l'espresso avvertimento che, decorso inutilmente tale termine, il contratto si intenderà "
        "risolto di diritto ai sensi dell'art. 1454 c.c., salvo in ogni caso il risarcimento del danno ai sensi "
        "dell'art. 1453 c.c.\n\nDistinti saluti.\n\n${mittente}\n"),
    "messa_in_mora": (
        "Oggetto: costituzione in mora e richiesta di pagamento — ${contratto}\n\n"
        "Con riferimento a ${contratto}, risultate debitori della somma di euro ${importo}, scaduta il ${scadenza} e "
        "non ancora pagata.\n\nCon la presente Vi costituisco formalmente in mora ai sensi dell'art. 1219 c.c. e Vi "
        "invito a pagare la somma di euro ${importo}, oltre agli interessi legali dalla scadenza al saldo (art. 1224 "
        "c.c.), entro ${termine_giorni} giorni dal ricevimento della presente, mediante ${modalita_pagamento}.\n\n"
        "La presente vale anche quale atto di interruzione della prescrizione ai sensi dell'art. 2943 c.c.\n\n"
        "In mancanza, mi riservo di agire nelle sedi competenti senza ulteriore avviso.\n\nDistinti saluti.\n\n"
        "${mittente}\n"),
    "recesso": (
        "Oggetto: esercizio del diritto di recesso ai sensi dell'art. 52 del D.Lgs. 6 settembre 2005, n. 206 "
        "(Codice del consumo)\n\n"
        "Con la presente comunico il recesso dal contratto ${contratto}, concluso il ${data_contratto}, relativo a "
        "${beni_servizi}, ricevuti il ${data_consegna} (ordine n. ${numero_ordine}).\n\n"
        "Chiedo il rimborso di tutti i pagamenti ricevuti, comprese le spese di consegna, entro quattordici giorni "
        "dal ricevimento della presente, come previsto dall'art. 56 del Codice del consumo, mediante "
        "${modalita_pagamento}.\n\nDistinti saluti.\n\n${mittente}\n"),
    "reclamo": (
        "Oggetto: reclamo — ${contratto}\n\n"
        "Con riferimento a ${contratto}, segnalo quanto segue: ${descrizione}.\n\n"
        "Ove si tratti di un bene di consumo non conforme al contratto, ricordo che il venditore è responsabile del "
        "difetto di conformità ai sensi degli artt. 128 e seguenti del D.Lgs. 206/2005 (Codice del consumo).\n\n"
        "Chiedo pertanto: ${richiesta}, entro ${termine_giorni} giorni dal ricevimento della presente.\n\n"
        "Distinti saluti.\n\n${mittente}\n"),
    "gdpr_accesso": (
        "Oggetto: richiesta di accesso ai dati personali ai sensi dell'art. 15 del Regolamento (UE) 2016/679\n\n"
        "Il/La sottoscritto/a ${mittente} chiede di conoscere se è in corso un trattamento di dati personali che lo/la "
        "riguardano e, in tal caso, di ottenerne copia e le informazioni previste dall'art. 15 del Regolamento (UE) "
        "2016/679: finalità, categorie di dati, destinatari, periodo di conservazione, origine dei dati, esistenza di "
        "processi decisionali automatizzati.\n\nRiferimenti utili per identificare i dati: ${riferimenti}.\n\n"
        "Chiedo riscontro entro un mese dal ricevimento (art. 12, paragrafo 3, del Regolamento). In mancanza, mi "
        "riservo di proporre reclamo al Garante per la protezione dei dati personali (art. 77 del Regolamento).\n\n"
        "Distinti saluti.\n\n${mittente}\n"),
    "gdpr_cancellazione": (
        "Oggetto: richiesta di cancellazione dei dati personali ai sensi dell'art. 17 del Regolamento (UE) 2016/679\n\n"
        "Il/La sottoscritto/a ${mittente} chiede la cancellazione dei dati personali che lo/la riguardano, ai sensi "
        "dell'art. 17 del Regolamento (UE) 2016/679, per il seguente motivo: ${motivo}.\n\n"
        "Chiedo inoltre che la cancellazione sia comunicata ai destinatari cui i dati sono stati trasmessi (art. 19 "
        "del Regolamento). Riferimenti utili per identificare i dati: ${riferimenti}.\n\n"
        "Chiedo riscontro entro un mese dal ricevimento (art. 12, paragrafo 3, del Regolamento). In mancanza, mi "
        "riservo di proporre reclamo al Garante per la protezione dei dati personali (art. 77 del Regolamento).\n\n"
        "Distinti saluti.\n\n${mittente}\n"),
}
TEMPLATES_EN = {
    "gdpr_accesso": (
        "Subject: subject access request under Article 15 of Regulation (EU) 2016/679\n\n"
        "I, ${mittente}, ask you to confirm whether you process personal data concerning me and, if so, to give me a "
        "copy of them and the information listed in Article 15 of Regulation (EU) 2016/679: purposes, categories of "
        "data, recipients, storage period, source, and any automated decision-making.\n\n"
        "Details to identify my data: ${riferimenti}.\n\nPlease answer within one month of receipt (Article 12(3)). "
        "Otherwise I may lodge a complaint with the supervisory authority (Article 77).\n\nKind regards,\n\n"
        "${mittente}\n"),
    "gdpr_cancellazione": (
        "Subject: request for erasure under Article 17 of Regulation (EU) 2016/679\n\n"
        "I, ${mittente}, ask you to erase the personal data concerning me under Article 17 of Regulation (EU) "
        "2016/679, on this ground: ${motivo}.\n\nPlease also notify the erasure to the recipients of the data "
        "(Article 19). Details to identify my data: ${riferimenti}.\n\nPlease answer within one month of receipt "
        "(Article 12(3)). Otherwise I may lodge a complaint with the supervisory authority (Article 77).\n\n"
        "Kind regards,\n\n${mittente}\n"),
}
FIELDS = ("mittente", "indirizzo_mittente", "destinatario", "indirizzo_destinatario", "luogo", "data", "mezzo",
          "contratto", "inadempimento", "termine_giorni", "importo", "scadenza", "modalita_pagamento",
          "data_contratto", "beni_servizi", "data_consegna", "numero_ordine", "descrizione", "richiesta",
          "riferimenti", "motivo")


@dataclass
class Letter:
    kind: str
    language: str
    text: str
    missing: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)


class _Missing(dict):
    def __init__(self, values: dict, language: str):
        super().__init__(values)
        self.language = language
        self.absent: list[str] = []

    def __missing__(self, key: str) -> str:
        if key not in self.absent:
            self.absent.append(key)
        return f"[DA COMPLETARE: {key}]" if self.language == "it" else f"[TO BE COMPLETED: {key}]"


def _clean(value) -> str:
    return re.sub(r"[ \t]+", " ", str(value)).strip()


def draft(kind: str, fields: dict, language: str = "it", today: date | None = None) -> Letter:
    """The letter text with its placeholders and the legal checks computed. ValueError on an unknown kind."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    language = "en" if str(language or "").lower().startswith("en") and kind in TEMPLATES_EN else "it"
    values = {k: _clean(v) for k, v in (fields or {}).items() if k in FIELDS and str(v or "").strip()}
    values.setdefault("data", (today or date.today()).strftime("%d/%m/%Y"))
    values.setdefault("mezzo", "PEC / raccomandata A/R" if language == "it" else "registered mail / e-mail")
    if kind in ("diffida", "messa_in_mora", "reclamo"):
        values.setdefault("termine_giorni", str(MIN_DIFFIDA_DAYS))
    checks = []
    if kind == "diffida":
        days = int(re.sub(r"\D", "", values["termine_giorni"]) or 0)
        checks.append(f"term of {days} days: " + ("at least 15 days, as art. 1454 c. 2 c.c. requires" if days >=
                      MIN_DIFFIDA_DAYS else "SHORTER than the 15 days of art. 1454 c. 2 c.c. (allowed only if the "
                      "parties agreed it or the nature of the contract justifies it)"))
    if kind == "recesso" and values.get("data_consegna"):
        try:
            last = compute_deadline(parse_date(values["data_consegna"]), 14, kind=SUBSTANTIVE)
            sent = parse_date(values["data"])
        except ValueError as exc:
            checks.append(f"withdrawal term not computed: {exc}")
        else:
            checks.append(f"withdrawal term: 14 days from the delivery {last.start.isoformat()} -> last day "
                          f"{last.end.isoformat()} (art. 52 c. 2 D.Lgs. 206/2005); the letter dated "
                          f"{sent.isoformat()} is " + ("IN TIME" if sent <= last.end else "LATE"))
    header = _HEADER_EN if language == "en" else _HEADER_IT
    body = (TEMPLATES_EN if language == "en" else TEMPLATES_IT)[kind]
    mapping = _Missing(values, language)
    text = Template(header + body).substitute(mapping)
    return Letter(kind, language, text, missing=mapping.absent, checks=checks)
