"""
Saved fixture feeds and pages for the tests of the "Society & Culture" agent (engine/domains/humanities/society). Written for the tests
(no real article text): the same story (the Nobel prize to Navi Pillay and the US sanctions) told by three outlets
with different numbers and words, an opinion column, a sport item, a local item, the strikes feed in the format of the
Ministry's list, a free and a paywalled article page, an OPML file. Never any live network in the tests.
"""

from __future__ import annotations

FATTO = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Il Fatto Quotidiano</title><link>https://www.ilfattoquotidiano.it</link>
<item>
  <title>Nobel per la Pace, Pillay contro le sanzioni Usa alla Corte penale internazionale: "Inaccettabili"</title>
  <link>https://www.ilfattoquotidiano.it/2026/10/10/nobel-pace-pillay-sanzioni-usa-corte-penale/1001/</link>
  <pubDate>Sat, 10 Oct 2026 14:38:00 +0000</pubDate>
  <category><![CDATA[Mondo]]></category>
  <dc:creator><![CDATA[Redazione Esteri]]></dc:creator>
  <description><![CDATA[La neo premio Nobel Navi Pillay attacca le sanzioni Usa contro la Corte penale internazionale: 120 giuristi firmano un appello. [&#8230;] L'articolo Nobel per la Pace proviene da Il Fatto Quotidiano.]]></description>
</item>
<item>
  <title>Il commento: la pace non si decide a Washington</title>
  <link>https://www.ilfattoquotidiano.it/2026/10/10/commento-pace-washington/1002/</link>
  <pubDate>Sat, 10 Oct 2026 12:00:00 +0000</pubDate>
  <dc:creator>Mario Rossi</dc:creator>
  <description>Una riflessione sulle sanzioni e sulla giustizia internazionale.</description>
</item>
<item>
  <title>Serie A, la Fiorentina batte il Napoli: gol decisivo al 90'</title>
  <link>https://www.ilfattoquotidiano.it/sport/calcio/2026/10/10/fiorentina-napoli/1003/</link>
  <pubDate>Sat, 10 Oct 2026 11:00:00 +0000</pubDate>
  <description>Partita combattuta allo stadio Franchi, decide un gol nel recupero.</description>
</item>
</channel></rss>
"""

CORRIERE = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Corriere della Sera - Esteri</title>
  <link href="https://www.corriere.it/esteri/"/>
  <entry>
    <title>Navi Pillay, premio Nobel per la pace, attacca le sanzioni Usa alla Corte penale: shock all'Aia</title>
    <link rel="alternate" href="https://www.corriere.it/esteri/26_ottobre_10/pillay-nobel-sanzioni-corte.shtml"/>
    <id>corriere-2001</id>
    <published>2026-10-10T09:15:00Z</published>
    <category term="Esteri"/>
    <author><name>Giulia Bianchi</name></author>
    <summary>La giurista sudafricana Pillay contro le sanzioni Usa: colpiti 9 giudici della Corte penale internazionale.</summary>
  </entry>
  <entry>
    <title>Legge di bilancio, il governo trova l'accordo sulle pensioni</title>
    <link rel="alternate" href="https://www.corriere.it/politica/26_ottobre_10/manovra-pensioni.shtml"/>
    <id>corriere-2002</id>
    <published>2026-10-10T08:00:00Z</published>
    <summary>Il ministro annuncia la misura in parlamento.</summary>
  </entry>
</feed>
"""

DOMANI = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Domani</title>
<item>
  <title>A Navi Pillay il Nobel per la pace. Vendetta Usa: sanzioni alla Corte penale</title>
  <link>https://www.editorialedomani.it/politica/mondo/pillay-nobel-sanzioni-corte-abc123</link>
  <pubDate>Fri, 09 Oct 2026 18:20:00 +0000</pubDate>
  <category>Mondo</category>
  <description>Il premio Nobel per la pace a Navi Pillay; la Casa Bianca risponde con le sanzioni alla Corte penale.</description>
</item>
<item>
  <title>Perché l'Europa deve difendere la Corte</title>
  <link>https://www.editorialedomani.it/commenti/europa-corte-def456</link>
  <pubDate>Sat, 10 Oct 2026 07:00:00 +0000</pubDate>
  <category>Commenti</category>
  <description>Opinione.</description>
</item>
</channel></rss>
"""

BOLOGNA = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>BolognaInDiretta</title>
<item>
  <title>Bologna, lavori in via Rizzoli: strada chiusa fino a lunedì</title>
  <link>https://www.bolognaindiretta.it/cronaca/2026/10/10/lavori-via-elisa/9001/</link>
  <pubDate>Sat, 10 Oct 2026 13:00:00 +0000</pubDate>
  <description>Il comune annuncia la chiusura per lavori.</description>
</item>
</channel></rss>
"""

STRIKES = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>Ministero delle Infrastrutture e dei Trasporti - Elenco Scioperi in Programma</title>
<item>
  <title>Data inizio: 12/10/2026 - Settore: Trasporto pubblico locale - Rilevanza: Locale - Regione: Emilia-Romagna - Provincia: Bologna</title>
  <description><![CDATA[modalità: 4 ORE: DALLE 8.30 ALLE 12.30<br/>Data fine: 12/10/2026<br/>Settore: Trasporto pubblico locale<br/>Rilevanza: Locale<br/>Regione: Emilia-Romagna<br/>Provincia: Bologna<br/>Sindacati: USB<br/>Categoria interessata: PERSONALE AUTOLINEE TOSCANE BOLOGNA<br/>Data proclamazione: 20/09/2026]]></description>
  <guid>http://scioperi.mit.gov.it/9001</guid>
</item>
<item>
  <title>Data inizio: 13/10/2026 - Settore: Ferroviario - Rilevanza: Nazionale - Regione:  Italia - Provincia: Tutte</title>
  <description><![CDATA[modalità: 21 ORE: DALLE 21.00 DEL 13/10 ALLE 18.00 DEL 14/10<br/>Data fine: 14/10/2026<br/>Settore: Ferroviario<br/>Rilevanza: Nazionale<br/>Regione:  Italia<br/>Provincia: Tutte<br/>Sindacati: CUB TRASPORTI<br/>Categoria interessata: PERSONALE GRUPPO FS]]></description>
  <guid>http://scioperi.mit.gov.it/9002</guid>
</item>
<item>
  <title>Data inizio: 12/10/2026 - Settore: Trasporto pubblico locale - Rilevanza: Locale - Regione: Puglia - Provincia: Bari</title>
  <description><![CDATA[modalità: 24 ORE<br/>Data fine: 12/10/2026<br/>Settore: Trasporto pubblico locale<br/>Rilevanza: Locale<br/>Regione: Puglia<br/>Provincia: Bari<br/>Sindacati: FILT-CGIL<br/>Categoria interessata: PERSONALE AMTAB]]></description>
  <guid>http://scioperi.mit.gov.it/9003</guid>
</item>
<item>
  <title>Data inizio: 30/11/2026 - Settore: Scuola - Rilevanza: Nazionale - Regione: Italia - Provincia: Tutte</title>
  <description><![CDATA[modalità: INTERA GIORNATA<br/>Data fine: 30/11/2026<br/>Settore: Scuola<br/>Rilevanza: Nazionale<br/>Regione: Italia<br/>Provincia: Tutte<br/>Sindacati: COBAS SCUOLA<br/>Categoria interessata: PERSONALE DOCENTE E ATA]]></description>
  <guid>http://scioperi.mit.gov.it/9004</guid>
</item>
</channel></rss>
"""

FREE_ARTICLE = """<!doctype html><html><head><title>Pillay e le sanzioni - Il Fatto Quotidiano</title>
<meta property="og:title" content="Nobel per la Pace, Pillay contro le sanzioni Usa">
<meta property="og:site_name" content="Il Fatto Quotidiano">
<meta property="og:description" content="La neo premio Nobel attacca le sanzioni.">
<meta property="article:published_time" content="2026-10-10T14:38:00+00:00">
<meta name="author" content="Redazione Esteri">
<script type="application/ld+json">{"@type": "NewsArticle", "isAccessibleForFree": true}</script>
</head><body><nav>Menu Home Politica</nav>
<article><h1>Nobel per la Pace, Pillay contro le sanzioni Usa</h1>
<p>La giurista sudafricana Navi Pillay ha definito le sanzioni inaccettabili. """ + "Testo pubblico dell'articolo. " * 40 + """</p>
<p>Ultima frase del pezzo.</p></article>
<footer>Copyright</footer></body></html>
"""

PAYWALLED_ARTICLE = """<!doctype html><html><head><title>Analisi riservata - Corriere della Sera</title>
<meta property="og:title" content="Analisi: cosa cambia per la Corte">
<meta property="og:description" content="Il riassunto pubblico dell'analisi.">
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "NewsArticle",
 "headline": "Analisi", "isAccessibleForFree": "False", "author": {"@type": "Person", "name": "Luca Verdi"}}]}</script>
</head><body><article><p>SECRET SUBSCRIBER TEXT that must never be read.</p></article>
<div class="paywall-box">Abbonati per continuare</div></body></html>
"""

OPML = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0"><head><title>My feeds</title></head><body>
  <outline text="ANSA" title="ANSA">
    <outline type="rss" text="ANSA - Top news" xmlUrl="https://www.ansa.it/sito/notizie/topnews/topnews_rss.xml" category="world"/>
  </outline>
  <outline type="rss" text="Il Tirreno Bologna" xmlUrl="https://www.iltirreno.it/bologna/rss" category="local"/>
  <outline type="rss" text="Duplicate Fatto" xmlUrl="https://www.ilfattoquotidiano.it/feed/"/>
  <outline type="rss" text="Bad" xmlUrl="javascript:alert(1)"/>
</body></opml>
"""

FEEDS = {
    "https://www.ilfattoquotidiano.it/feed/": FATTO,
    "https://www.corriere.it/dynamic-feed/rss/section/Esteri.xml": CORRIERE,
    "https://www.editorialedomani.it/rss": DOMANI,
    "https://www.bolognaindiretta.it/feed/": BOLOGNA,
    "https://scioperi.mit.gov.it/mit2/public/scioperi/rss": STRIKES,
    "https://www.ilfattoquotidiano.it/2026/10/10/nobel-pace-pillay-sanzioni-usa-corte-penale/1001/": FREE_ARTICLE,
    "https://www.corriere.it/esteri/analisi-riservata.shtml": PAYWALLED_ARTICLE,
}


def fake_download(calls: list | None = None):
    """A replacement of engine.domains.humanities.society.fetch.download serving the fixtures (HTTP 403 for anything else)."""
    from engine.tools.web.rss import FeedError

    async def download(url, public_only=False, cap=None, headers=None):
        if calls is not None:
            calls.append(url)
        if url not in FEEDS:
            raise FeedError("the site answered HTTP 403")
        return FEEDS[url].encode("utf-8")
    return download
