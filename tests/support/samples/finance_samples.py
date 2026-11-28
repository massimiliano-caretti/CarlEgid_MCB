"""
Sample accounting and bank files for the I66 / I67 / I70 tests (engine/formats/finance): an itcc-ci XBRL instance with two
years, an IFRS inline XBRL report, camt.053, pain.001 (with errors), pain.008, MT940, OFX, QIF, a CBI RH flat file
built record by record, invoices to match, and an OECD SAF-T 2.0 audit file. All data invented.
"""

ITCC = b'''<?xml version="1.0" encoding="UTF-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:link="http://www.xbrl.org/2003/linkbase"
 xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
 xmlns:itcc-ci="http://www.infocamere.it/itnn/fr/itcc/ci/2018-11-04" xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
 <link:schemaRef xlink:type="simple" xlink:href="itcc-ci-2018-11-04.xsd"/>
 <xbrli:context id="i_2023"><xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2023-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:context id="i_2022"><xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2022-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:context id="d_2023"><xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="d_2022"><xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2022-01-01</xbrli:startDate><xbrli:endDate>2022-12-31</xbrli:endDate></xbrli:period></xbrli:context>
 <xbrli:context id="i_2023_dim"><xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier><xbrli:segment><xbrldi:explicitMember dimension="itcc-ci:Axis">itcc-ci:Member</xbrldi:explicitMember></xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2023-12-31</xbrli:instant></xbrli:period></xbrli:context>
 <xbrli:unit id="eur"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>
 <xbrli:unit id="eps"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator></xbrli:divide></xbrli:unit>
 <itcc-ci:DatiAnagraficiDenominazione contextRef="d_2023">ROSSI SRL</itcc-ci:DatiAnagraficiDenominazione>
 <itcc-ci:TotaleImmobilizzazioni contextRef="i_2023" unitRef="eur" decimals="0">400000</itcc-ci:TotaleImmobilizzazioni>
 <itcc-ci:AttivoCircolanteRimanenzeTotaleRimanenze contextRef="i_2023" unitRef="eur" decimals="0">100000</itcc-ci:AttivoCircolanteRimanenzeTotaleRimanenze>
 <itcc-ci:TotaleAttivoCircolante contextRef="i_2023" unitRef="eur" decimals="0">600000</itcc-ci:TotaleAttivoCircolante>
 <itcc-ci:TotaleAttivo contextRef="i_2023" unitRef="eur" decimals="0">1000000</itcc-ci:TotaleAttivo>
 <itcc-ci:TotaleAttivo contextRef="i_2023_dim" unitRef="eur" decimals="0">5</itcc-ci:TotaleAttivo>
 <itcc-ci:TotalePassivo contextRef="i_2023" unitRef="eur" decimals="0">1000000</itcc-ci:TotalePassivo>
 <itcc-ci:PatrimonioNettoTotalePatrimonioNetto contextRef="i_2023" unitRef="eur" decimals="0">400000</itcc-ci:PatrimonioNettoTotalePatrimonioNetto>
 <itcc-ci:PatrimonioNettoUtilePerditaEsercizio contextRef="i_2023" unitRef="eur" decimals="0">50000</itcc-ci:PatrimonioNettoUtilePerditaEsercizio>
 <itcc-ci:DebitiEsigibiliEntroEsercizioSuccessivo contextRef="i_2023" unitRef="eur" decimals="0">300000</itcc-ci:DebitiEsigibiliEntroEsercizioSuccessivo>
 <itcc-ci:TotaleAttivo contextRef="i_2022" unitRef="eur" decimals="0">900000</itcc-ci:TotaleAttivo>
 <itcc-ci:TotalePassivo contextRef="i_2022" unitRef="eur" decimals="0">900500</itcc-ci:TotalePassivo>
 <itcc-ci:PatrimonioNettoTotalePatrimonioNetto contextRef="i_2022" unitRef="eur" decimals="0">350000</itcc-ci:PatrimonioNettoTotalePatrimonioNetto>
 <itcc-ci:ValoreProduzioneRicaviVenditePrestazioni contextRef="d_2023" unitRef="eur" decimals="0">2000000</itcc-ci:ValoreProduzioneRicaviVenditePrestazioni>
 <itcc-ci:TotaleValoreProduzione contextRef="d_2023" unitRef="eur" decimals="0">2050000</itcc-ci:TotaleValoreProduzione>
 <itcc-ci:TotaleCostiProduzione contextRef="d_2023" unitRef="eur" decimals="0">1950000</itcc-ci:TotaleCostiProduzione>
 <itcc-ci:DifferenzaValoreCostiProduzione contextRef="d_2023" unitRef="eur" decimals="0">100000</itcc-ci:DifferenzaValoreCostiProduzione>
 <itcc-ci:CostiProduzioneAmmortamentiSvalutazioniTotaleAmmortamentiSvalutazioni contextRef="d_2023" unitRef="eur" decimals="0">30000</itcc-ci:CostiProduzioneAmmortamentiSvalutazioniTotaleAmmortamentiSvalutazioni>
 <itcc-ci:ProventiOneriFinanziariTotaleInteressiAltriOneriFinanziari contextRef="d_2023" unitRef="eur" decimals="0">25000</itcc-ci:ProventiOneriFinanziariTotaleInteressiAltriOneriFinanziari>
 <itcc-ci:RisultatoPrimaImposte contextRef="d_2023" unitRef="eur" decimals="0">70000</itcc-ci:RisultatoPrimaImposte>
 <itcc-ci:ImposteRedditoEsercizioCorrentiDifferiteAnticipateTotaleImposteRedditoEsercizioCorrentiDifferiteAnticipate contextRef="d_2023" unitRef="eur" decimals="0">20000</itcc-ci:ImposteRedditoEsercizioCorrentiDifferiteAnticipateTotaleImposteRedditoEsercizioCorrentiDifferiteAnticipate>
 <itcc-ci:UtilePerditaEsercizio contextRef="d_2023" unitRef="eur" decimals="0">50000</itcc-ci:UtilePerditaEsercizio>
 <itcc-ci:ValoreProduzioneRicaviVenditePrestazioni contextRef="d_2022" unitRef="eur" decimals="0">1800000</itcc-ci:ValoreProduzioneRicaviVenditePrestazioni>
 <itcc-ci:UtilePerditaEsercizio contextRef="d_2022" unitRef="eur" decimals="0">40000</itcc-ci:UtilePerditaEsercizio>
 <itcc-ci:AltriRicaviProventiAltri contextRef="d_2023" unitRef="eur" decimals="0">50000</itcc-ci:AltriRicaviProventiAltri>
 <itcc-ci:UtileBase contextRef="d_2023" unitRef="eps" decimals="2">1.25</itcc-ci:UtileBase>
</xbrli:xbrl>'''

IXBRL = b'''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12" xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:ifrs-full="http://xbrl.ifrs.org/taxonomy/2022-03-24/ifrs-full" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
 xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
<head><title>Annual report</title></head>
<body>
<div style="display:none"><ix:header><ix:references><link:schemaRef xlink:type="simple" xlink:href="https://example.com/acme-2023.xsd"/></ix:references>
<ix:resources>
<xbrli:context id="c2023"><xbrli:entity><xbrli:identifier scheme="http://standards.iso.org/iso/17442">5299000ABCDEFGHIJK12</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2023-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:context id="d2023"><xbrli:entity><xbrli:identifier scheme="http://standards.iso.org/iso/17442">5299000ABCDEFGHIJK12</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2023-01-01</xbrli:startDate><xbrli:endDate>2023-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:unit id="EUR"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<p>Company: <ix:nonNumeric name="ifrs-full:NameOfReportingEntityOrOtherMeansOfIdentification" contextRef="d2023">ACME S.p.A.</ix:nonNumeric></p>
<table>
<tr><td>Total assets</td><td><ix:nonFraction name="ifrs-full:Assets" contextRef="c2023" unitRef="EUR" decimals="-3" scale="3" format="ixt:num-dot-decimal">12,500</ix:nonFraction></td></tr>
<tr><td>Equity</td><td><ix:nonFraction name="ifrs-full:Equity" contextRef="c2023" unitRef="EUR" decimals="-3" scale="3" format="ixt:num-dot-decimal">5,000</ix:nonFraction></td></tr>
<tr><td>Liabilities</td><td><ix:nonFraction name="ifrs-full:Liabilities" contextRef="c2023" unitRef="EUR" decimals="-3" scale="3" format="ixt:num-dot-decimal">7,500</ix:nonFraction></td></tr>
<tr><td>Revenue</td><td><ix:nonFraction name="ifrs-full:Revenue" contextRef="d2023" unitRef="EUR" decimals="-3" scale="3" format="ixt:num-comma-decimal">20.000</ix:nonFraction></td></tr>
<tr><td>Loss</td><td>(<ix:nonFraction name="ifrs-full:ProfitLoss" contextRef="d2023" unitRef="EUR" decimals="-3" scale="3" sign="-" format="ixt:num-dot-decimal">250</ix:nonFraction>)</td></tr>
<tr><td>Other</td><td><ix:nonFraction name="ifrs-full:OtherIncome" contextRef="d2023" unitRef="EUR" decimals="0" format="ixt:fixed-zero">-</ix:nonFraction></td></tr>
</table>
</body></html>'''
CAMT053 = b'''<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">
<BkToCstmrStmt><GrpHdr><MsgId>STMT-1</MsgId><CreDtTm>2024-02-01T08:00:00</CreDtTm></GrpHdr>
<Stmt><Id>S-2024-01</Id><ElctrncSeqNb>12</ElctrncSeqNb>
<Acct><Id><IBAN>IT60X0542811101000000123456</IBAN></Id><Ccy>EUR</Ccy><Ownr><Nm>Rossi Srl</Nm></Ownr></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2024-01-01</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">1950.50</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2024-01-31</Dt></Dt></Bal>
<TxsSummry><TtlNtries><NbOfNtries>2</NbOfNtries><Sum>1489.50</Sum></TtlNtries></TxsSummry>
<Ntry><Amt Ccy="EUR">1220.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2024-01-10</Dt></BookgDt><ValDt><Dt>2024-01-10</Dt></ValDt><AcctSvcrRef>BR-1</AcctSvcrRef>
<BkTxCd><Domn><Cd>PMNT</Cd><Fmly><Cd>RCDT</Cd><SubFmlyCd>ESCT</SubFmlyCd></Fmly></Domn></BkTxCd>
<NtryDtls><TxDtls><Refs><EndToEndId>E2E-77</EndToEndId></Refs><RltdPties><Dbtr><Nm>Bianchi SpA</Nm></Dbtr><DbtrAcct><Id><IBAN>DE89370400440532013000</IBAN></Id></DbtrAcct></RltdPties>
<RmtInf><Ustrd>Saldo fattura 15/2024</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="EUR">269.50</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>2024-01-20</Dt></BookgDt><ValDt><Dt>2024-01-20</Dt></ValDt>
<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>Enel Energia</Nm></Cdtr></RltdPties><RmtInf><Ustrd>Bolletta gennaio</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>'''

PAIN001_03 = b'''<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"><CstmrCdtTrfInitn>
<GrpHdr><MsgId>M1</MsgId><CreDtTm>2024-03-01T10:00:00</CreDtTm><NbOfTxs>2</NbOfTxs><CtrlSum>300.00</CtrlSum><InitgPty><Nm>Rossi Srl</Nm></InitgPty></GrpHdr>
<PmtInf><PmtInfId>P1</PmtInfId><PmtMtd>TRF</PmtMtd><NbOfTxs>2</NbOfTxs><CtrlSum>350.00</CtrlSum><ReqdExctnDt>2024-03-05</ReqdExctnDt>
<Dbtr><Nm>Rossi Srl</Nm></Dbtr><DbtrAcct><Id><IBAN>IT60X0542811101000000123456</IBAN></Id></DbtrAcct><DbtrAgt><FinInstnId><BIC>BCITITMM</BIC></FinInstnId></DbtrAgt>
<CdtTrfTxInf><PmtId><EndToEndId>E1</EndToEndId></PmtId><Amt><InstdAmt Ccy="EUR">100.00</InstdAmt></Amt><Cdtr><Nm>Verdi</Nm></Cdtr><CdtrAcct><Id><IBAN>DE89370400440532013000</IBAN></Id></CdtrAcct><RmtInf><Ustrd>Fattura 7</Ustrd></RmtInf></CdtTrfTxInf>
<CdtTrfTxInf><PmtId><EndToEndId>E1</EndToEndId></PmtId><Amt><InstdAmt Ccy="EUR">200.00</InstdAmt></Amt><Cdtr><Nm>Neri</Nm></Cdtr><CdtrAcct><Id><IBAN>DE89370400440532013001</IBAN></Id></CdtrAcct></CdtTrfTxInf>
</PmtInf></CstmrCdtTrfInitn></Document>'''

PAIN008 = b'''<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.008.001.02"><CstmrDrctDbtInitn>
<GrpHdr><MsgId>DD1</MsgId><CreDtTm>2024-03-01T10:00:00</CreDtTm><NbOfTxs>1</NbOfTxs><CtrlSum>49.90</CtrlSum><InitgPty><Nm>Palestra</Nm></InitgPty></GrpHdr>
<PmtInf><PmtInfId>B1</PmtInfId><PmtMtd>DD</PmtMtd><NbOfTxs>1</NbOfTxs><CtrlSum>49.90</CtrlSum><PmtTpInf><SvcLvl><Cd>SEPA</Cd></SvcLvl><LclInstrm><Cd>CORE</Cd></LclInstrm><SeqTp>RCUR</SeqTp></PmtTpInf>
<ReqdColltnDt>2024-03-10</ReqdColltnDt><Cdtr><Nm>Palestra</Nm></Cdtr><CdtrAcct><Id><IBAN>IT60X0542811101000000123456</IBAN></Id></CdtrAcct><CdtrAgt><FinInstnId><BIC>BCITITMM</BIC></FinInstnId></CdtrAgt>
<CdtrSchmeId><Id><PrvtId><Othr><Id>IT66ZZZA1B2C3D4E5F6G7H8</Id></Othr></PrvtId></Id></CdtrSchmeId>
<DrctDbtTxInf><PmtId><EndToEndId>D1</EndToEndId></PmtId><InstdAmt Ccy="EUR">49.90</InstdAmt><DrctDbtTx><MndtRltdInf><MndtId>MAND-1</MndtId><DtOfSgntr>2023-01-15</DtOfSgntr></MndtRltdInf></DrctDbtTx>
<DbtrAgt><FinInstnId><BIC>DEUTDEFF</BIC></FinInstnId></DbtrAgt><Dbtr><Nm>Mario Bianchi</Nm></Dbtr><DbtrAcct><Id><IBAN>DE89370400440532013000</IBAN></Id></DbtrAcct></DrctDbtTxInf>
</PmtInf></CstmrDrctDbtInitn></Document>'''

MT940 = b''':20:STARTUMS
:25:DE89370400440532013000
:28C:00001/001
:60F:C240101EUR1000,00
:61:2401100110CR1220,00NTRFE2E-77//BR1
:86:166?00SEPA-UEBERWEISUNG?20Saldo fattura 15/2024?32Bianchi SpA
:61:240120DR269,50NDDTNONREF
:86:Bolletta gennaio Enel
:62F:C240131EUR1950,50
:64:C240131EUR1950,50
-
'''

OFX = b'''OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20240201<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<STMTRS><CURDEF>EUR<BANKACCTFROM><BANKID>12345<ACCTID>987654<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20240101<DTEND>20240131
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20240110<TRNAMT>1220.00<FITID>A1<NAME>Bianchi SpA<MEMO>Saldo fattura 15/2024</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20240120120000[0:GMT]<TRNAMT>-269.50<FITID>A2<NAME>Enel Energia</STMTTRN>
</BANKTRANLIST><LEDGERBAL><BALAMT>1950.50<DTASOF>20240131</LEDGERBAL><AVAILBAL><BALAMT>1900.00<DTASOF>20240131</AVAILBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
'''

QIF = b'''!Type:Bank
D31/01/2024
T-269.50
PEnel Energia
MBolletta gennaio
^
D10/01/2024
T1,220.00
PBianchi SpA
MSaldo fattura 15/2024
N15
^
'''


def cbi_record(kind, fields):
    line = [" "] * 120
    line[1:3] = kind
    for start, text in fields.items():
        for offset, ch in enumerate(text):
            line[start - 1 + offset] = ch
    return "".join(line)


def cbi_file():
    rows = [cbi_record("RH", {4: "03069", 9: "05428", 14: "010224", 20: "FLUSSO1"})]
    rows.append(cbi_record("61", {4: "0000001", 24: "05428", 52: "X", 53: "05428", 58: "11101", 63: "000000123456",
                                  75: "EUR", 78: "010124", 84: "C", 85: "000000001000,00", 100: "IT", 102: "60"}))
    rows.append(cbi_record("62", {4: "0000001", 11: "001", 14: "100124", 20: "100124", 26: "C",
                                  27: "000000001220,00", 42: "48", 62: "BR1", 78: "BONIFICO A VS FAVORE"}))
    rows.append(cbi_record("63", {4: "0000001", 11: "001", 14: "ORD: BIANCHI SPA  SALDO FATTURA 15/2024"}))
    rows.append(cbi_record("62", {4: "0000001", 11: "002", 14: "200124", 20: "200124", 26: "D",
                                  27: "000000000269,50", 42: "50", 78: "ADDEBITO SDD ENEL"}))
    rows.append(cbi_record("64", {4: "0000001", 11: "EUR", 14: "310124", 20: "C", 21: "000000001950,50",
                                  36: "C", 37: "000000001950,50"}))
    rows.append(cbi_record("EF", {4: "03069", 9: "05428", 14: "010224", 20: "FLUSSO1", 46: "0000001",
                                  83: "0000007"}))
    return ("\r\n".join(rows) + "\r\n").encode("latin-1")


INVOICES = [
    {"number": "15/2024", "date": "2024-01-02", "total": "1220.00", "customer": "Bianchi S.p.A.", "direction": "issued"},
    {"numero": "A-9", "data": "2024-01-05", "importo": 500, "cliente": "Gialli Srl"},
    {"number": "E-2024-1", "date": "2024-01-15", "amount": 269.50, "supplier": "Enel Energia SpA",
     "direction": "received"},
]


SAFT = b'''<?xml version="1.0" encoding="UTF-8"?>
<AuditFile xmlns="urn:OECD:StandardAuditFile-Tax:2.00">
<Header><AuditFileVersion>2.00</AuditFileVersion><AuditFileCountry>IT</AuditFileCountry><AuditFileDateCreated>2024-02-15</AuditFileDateCreated>
<SoftwareCompanyName>Contabilita Facile</SoftwareCompanyName><SoftwareID>CF</SoftwareID><SoftwareVersion>3.1</SoftwareVersion>
<Company><RegistrationNumber>01234567890</RegistrationNumber><Name>Rossi Srl</Name><TaxRegistration><TaxRegistrationNumber>IT01234567890</TaxRegistrationNumber></TaxRegistration></Company>
<DefaultCurrencyCode>EUR</DefaultCurrencyCode>
<SelectionCriteria><SelectionStartDate>2024-01-01</SelectionStartDate><SelectionEndDate>2024-01-31</SelectionEndDate></SelectionCriteria>
<TaxAccountingBasis>A</TaxAccountingBasis></Header>
<MasterFiles>
<GeneralLedgerAccounts>
<Account><AccountID>1010</AccountID><AccountDescription>Banca</AccountDescription><StandardAccountID>18</StandardAccountID><AccountType>GL</AccountType><OpeningDebitBalance>1000.00</OpeningDebitBalance><ClosingDebitBalance>2220.00</ClosingDebitBalance></Account>
<Account><AccountID>1200</AccountID><AccountDescription>Crediti verso clienti</AccountDescription><AccountType>GL</AccountType><OpeningDebitBalance>1220.00</OpeningDebitBalance><ClosingDebitBalance>1220.00</ClosingDebitBalance></Account>
<Account><AccountID>2000</AccountID><AccountDescription>Capitale</AccountDescription><AccountType>GL</AccountType><OpeningCreditBalance>2220.00</OpeningCreditBalance><ClosingCreditBalance>2220.00</ClosingCreditBalance></Account>
<Account><AccountID>4000</AccountID><AccountDescription>Ricavi</AccountDescription><AccountType>GL</AccountType><OpeningCreditBalance>0.00</OpeningCreditBalance><ClosingCreditBalance>1000.00</ClosingCreditBalance></Account>
<Account><AccountID>2600</AccountID><AccountDescription>IVA a debito</AccountDescription><AccountType>GL</AccountType><OpeningCreditBalance>0.00</OpeningCreditBalance><ClosingCreditBalance>220.00</ClosingCreditBalance></Account>
</GeneralLedgerAccounts>
<Customers><Customer><CompanyStructure><RegistrationNumber>09876543210</RegistrationNumber><Name>Bianchi SpA</Name></CompanyStructure><CustomerID>C1</CustomerID><AccountID>1200</AccountID></Customer></Customers>
<Suppliers><Supplier><CompanyStructure><Name>Enel Energia</Name></CompanyStructure><SupplierID>S1</SupplierID></Supplier></Suppliers>
<TaxTable><TaxTableEntry><TaxType>IVA</TaxType><Description>Imposta sul valore aggiunto</Description><TaxCodeDetails><TaxCode>22</TaxCode><TaxPercentage>22</TaxPercentage><Description>Aliquota ordinaria</Description></TaxCodeDetails></TaxTableEntry></TaxTable>
</MasterFiles>
<GeneralLedgerEntries><NumberOfEntries>2</NumberOfEntries><TotalDebit>2440.00</TotalDebit><TotalCredit>2440.00</TotalCredit>
<Journal><JournalID>VEN</JournalID><Description>Vendite</Description><Type>S</Type>
<Transaction><TransactionID>T1</TransactionID><Period>1</Period><PeriodYear>2024</PeriodYear><TransactionDate>2024-01-05</TransactionDate><Description>Fattura 15/2024</Description>
<Line><RecordID>1</RecordID><AccountID>1200</AccountID><CustomerID>C1</CustomerID><DebitAmount><Amount>1220.00</Amount></DebitAmount></Line>
<Line><RecordID>2</RecordID><AccountID>4000</AccountID><CreditAmount><Amount>1000.00</Amount></CreditAmount></Line>
<Line><RecordID>3</RecordID><AccountID>2600</AccountID><CreditAmount><Amount>220.00</Amount></CreditAmount></Line>
</Transaction></Journal>
<Journal><JournalID>BAN</JournalID><Description>Banca</Description>
<Transaction><TransactionID>T2</TransactionID><Period>1</Period><PeriodYear>2024</PeriodYear><TransactionDate>2024-01-10</TransactionDate><Description>Incasso fattura 15/2024</Description>
<Line><RecordID>1</RecordID><AccountID>1010</AccountID><DebitAmount><Amount>1220.00</Amount></DebitAmount></Line>
<Line><RecordID>2</RecordID><AccountID>1200</AccountID><CustomerID>C1</CustomerID><CreditAmount><Amount>1220.00</Amount></CreditAmount></Line>
</Transaction></Journal>
</GeneralLedgerEntries>
</AuditFile>'''
