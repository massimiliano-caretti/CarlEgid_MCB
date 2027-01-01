"""
Code lists of the FatturaPA format, from the technical specifications of the Agenzia delle Entrate: "Specifiche
tecniche operative del formato della FatturaPA", Allegato A, versione 1.9 (in force from 1 April 2025; XML schema
FPA12 / FPR12 1.2.x; simplified invoice FSM10 1.0.x). Descriptions are short English renderings of the official
Italian labels; the codes are the official ones. Code lists change with new versions of the specifications: an
unknown code is reported as a warning, never silently accepted or rejected.
"""

from __future__ import annotations

SPEC_VERSION = "FatturaPA technical specifications (Allegato A) v1.9, schema FPA12/FPR12 1.2.x, FSM10 1.0.x"

DOCUMENT_TYPES = {
    "TD01": "invoice", "TD02": "down payment on invoice", "TD03": "down payment on fee note",
    "TD04": "credit note", "TD05": "debit note", "TD06": "fee note (parcella)",
    "TD07": "simplified invoice", "TD08": "simplified credit note", "TD09": "simplified debit note",
    "TD16": "reverse charge integration (domestic)", "TD17": "integration / self-invoice for services bought abroad",
    "TD18": "integration for intra-EU purchases of goods", "TD19": "integration / self-invoice for goods (art. 17 c.2)",
    "TD20": "self-invoice for regularisation", "TD21": "self-invoice for exceeding the plafond",
    "TD22": "extraction of goods from a VAT warehouse", "TD23": "extraction from a VAT warehouse with VAT payment",
    "TD24": "deferred invoice (art. 21 c.4 a)", "TD25": "deferred invoice (art. 21 c.4 third period b)",
    "TD26": "sale of depreciable assets / internal transfers", "TD27": "self-invoice for self-consumption or free transfers",
    "TD28": "purchases from San Marino with VAT (paper invoice)",
    "TD29": "notice of missing or irregular invoicing (spec. 1.9)",
}
SIMPLIFIED_TYPES = ("TD07", "TD08", "TD09")

FISCAL_REGIMES = {
    "RF01": "ordinary", "RF02": "minimum taxpayers", "RF04": "agriculture and fishing", "RF05": "salts and tobaccos",
    "RF06": "match trade", "RF07": "publishing", "RF08": "public telephone services",
    "RF09": "resale of transport documents", "RF10": "entertainment and games", "RF11": "travel agencies",
    "RF12": "agritourism", "RF13": "door-to-door sales", "RF14": "used goods, art, antiques (margin)",
    "RF15": "auction agencies", "RF16": "VAT cash accounting (public bodies)", "RF17": "VAT cash accounting",
    "RF18": "other", "RF19": "flat-rate regime (forfettario)", "RF20": "cross-border VAT franchise (spec. 1.9)",
}

NATURES = {
    "N1": "excluded (art. 15)", "N2.1": "not subject (arts. 7-7septies)", "N2.2": "not subject (other cases)",
    "N3.1": "non-taxable: exports", "N3.2": "non-taxable: intra-EU supplies", "N3.3": "non-taxable: to San Marino",
    "N3.4": "non-taxable: assimilated to exports", "N3.5": "non-taxable: declaration of intent",
    "N3.6": "non-taxable: other", "N4": "exempt", "N5": "margin scheme / VAT not shown",
    "N6.1": "reverse charge: scrap", "N6.2": "reverse charge: gold and silver", "N6.3": "reverse charge: construction subcontracting",
    "N6.4": "reverse charge: buildings", "N6.5": "reverse charge: mobile phones", "N6.6": "reverse charge: electronic products",
    "N6.7": "reverse charge: construction-related services", "N6.8": "reverse charge: energy sector",
    "N6.9": "reverse charge: other", "N7": "VAT paid in another EU state",
}
GENERIC_NATURES = ("N2", "N3", "N6")          # no longer accepted since 1 January 2021 (SdI error 00445)
# Natures whose amounts usually make the 2.00 EUR stamp duty due above 77.47 EUR (exports and intra-EU supplies
# N3.1-N3.4 are exempt from it); a hint only: the rule has more exceptions than a format check can know
STAMP_NATURES = ("N1", "N2.1", "N2.2", "N3.5", "N3.6", "N4")
STAMP_THRESHOLD = "77.47"
STAMP_AMOUNT = "2.00"

PAYMENT_CONDITIONS = {"TP01": "instalments", "TP02": "full payment", "TP03": "advance"}
PAYMENT_METHODS = {
    "MP01": "cash", "MP02": "cheque", "MP03": "banker's draft", "MP04": "cash at the Treasury", "MP05": "bank transfer",
    "MP06": "promissory note", "MP07": "bank payment slip", "MP08": "payment card", "MP09": "RID direct debit",
    "MP10": "RID utilities", "MP11": "fast RID", "MP12": "RIBA", "MP13": "MAV", "MP14": "Treasury receipt",
    "MP15": "transfer to special accounting accounts", "MP16": "bank domiciliation", "MP17": "postal domiciliation",
    "MP18": "postal current account slip", "MP19": "SEPA Direct Debit", "MP20": "SEPA Direct Debit CORE",
    "MP21": "SEPA Direct Debit B2B", "MP22": "deduction from sums already collected", "MP23": "PagoPA",
}
WITHHOLDING_TYPES = {
    "RT01": "withholding tax, natural persons", "RT02": "withholding tax, legal persons", "RT03": "INPS contribution",
    "RT04": "ENASARCO contribution", "RT05": "ENPAM contribution", "RT06": "other social security contribution",
}
PENSION_FUNDS = {
    "TC01": "Cassa Forense (lawyers)", "TC02": "Cassa dottori commercialisti", "TC03": "Cassa geometri",
    "TC04": "Inarcassa (engineers, architects)", "TC05": "Cassa del notariato", "TC06": "Cassa ragionieri e periti commerciali",
    "TC07": "ENASARCO", "TC08": "ENPACL", "TC09": "ENPAM", "TC10": "ENPAF", "TC11": "ENPAV", "TC12": "ENPAIA",
    "TC13": "Fondo impiegati imprese di spedizione e agenzie marittime", "TC14": "INPGI", "TC15": "ONAOSI",
    "TC16": "CASAGIT", "TC17": "EPPI", "TC18": "EPAP", "TC19": "ENPAB", "TC20": "ENPAPI", "TC21": "ENPAP", "TC22": "INPS",
}
VAT_DUE = {"I": "immediate", "D": "deferred", "S": "split payment"}

# SdI notification files that travel with invoices (zip downloaded from the Cassetto fiscale / an intermediary)
SDI_NOTIFICATIONS = {
    "RicevutaConsegna": "delivery receipt (RC)", "NotificaScarto": "rejection notice (NS)",
    "NotificaMancataConsegna": "failed delivery notice (MC)", "RicevutaImpossibilitaRecapito": "delivery impossible (AT)",
    "NotificaEsito": "outcome notice (NE)", "NotificaEsitoCommittente": "customer outcome (EC)",
    "NotificaDecorrenzaTermini": "terms elapsed notice (DT)", "AttestazioneTrasmissioneFattura": "transmission certificate (AT)",
    "MetadatiInvioFile": "file metadata (MT)", "ScartoEsitoCommittente": "customer outcome rejected (SE)",
}
