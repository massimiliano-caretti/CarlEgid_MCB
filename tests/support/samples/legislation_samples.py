"""Small Akoma Ntoso and NIR (Normattiva) documents for the legislation tests: two versions of the same act."""

AKN_NS = "http://docs.oasis-open.org/legaldocml/ns/akn/3.0"


def akn(version_date: str, article2_paragraph1: str, extra_article: bool = False, drop_article3: bool = False,
        article4_num: str = "4") -> str:
    article3 = "" if drop_article3 else """
        <article eId="art_3"><num>Art. 3</num><heading>Sanzioni</heading>
          <paragraph eId="art_3__para_1"><num>1.</num><content><p>Chi viola l'articolo 2 paga una sanzione.</p></content></paragraph>
        </article>"""
    extra = """
        <article eId="art_2bis"><num>Art. 2-bis</num><heading>Deroghe</heading>
          <paragraph eId="art_2bis__para_1"><num>1.</num><content><p>Sono ammesse deroghe per i comuni montani.</p></content></paragraph>
        </article>""" if extra_article else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<akomaNtoso xmlns="{AKN_NS}">
  <act name="legge">
    <meta>
      <identification source="#source">
        <FRBRWork><FRBRthis value="/akn/it/act/legge/stato/2020-03-01/12/!main"/><FRBRuri value="/akn/it/act/legge/stato/2020-03-01/12"/>
          <FRBRdate date="2020-03-01" name="Generation"/><FRBRauthor href="#parlamento"/><FRBRcountry value="it"/>
          <FRBRnumber value="12"/><FRBRname value="legge"/></FRBRWork>
        <FRBRExpression><FRBRthis value="/akn/it/act/legge/stato/2020-03-01/12/ita@{version_date}/!main"/>
          <FRBRdate date="{version_date}" name="version"/><FRBRauthor href="#parlamento"/><FRBRlanguage language="ita"/></FRBRExpression>
      </identification>
      <lifecycle source="#source">
        <eventRef eId="e1" date="2020-03-01" source="#ro1" type="generation"/>
        <eventRef eId="e2" date="{version_date}" source="#ro2" type="amendment"/>
      </lifecycle>
      <analysis source="#source"><passiveModifications>
        <textualMod type="substitution" eId="pmod_1"><source href="#ro2"/><destination href="#art_2__para_1"/></textualMod>
      </passiveModifications></analysis>
      <temporalData source="#source"><temporalGroup eId="tg1"><timeInterval start="#e1" refersTo="#inForce"/></temporalGroup></temporalData>
    </meta>
    <preface><p><docType>LEGGE</docType> <docDate date="2020-03-01">1 marzo 2020</docDate>, n. <docNumber>12</docNumber></p>
      <p><docTitle>Norme sulla raccolta differenziata</docTitle></p></preface>
    <body>
      <chapter eId="chp_1"><num>Capo I</num><heading>Disposizioni generali</heading>
        <article eId="art_1" period="#tg1"><num>Art. 1</num><heading>Oggetto</heading>
          <paragraph eId="art_1__para_1"><num>1.</num><content><p>La presente legge disciplina la raccolta dei rifiuti.</p></content></paragraph>
        </article>
        <article eId="art_2"><num>Art. 2</num><heading>Obblighi</heading>
          <paragraph eId="art_2__para_1"><num>1.</num><content><p>{article2_paragraph1}</p></content></paragraph>
          <paragraph eId="art_2__para_2"><num>2.</num>
            <list eId="art_2__para_2__list_1"><intro><p>I comuni:</p></intro>
              <point eId="art_2__para_2__list_1__point_a"><num>a)</num><content><p>organizzano la raccolta, come previsto dall'<ref href="/akn/it/act/decretoLegislativo/stato/2006-04-03/152/!main#art_181">articolo 181 del decreto legislativo n. 152 del 2006</ref>;</p></content></point>
              <point eId="art_2__para_2__list_1__point_b"><num>b)</num><content><p>informano i cittadini.</p></content></point>
            </list>
          </paragraph>
        </article>{extra}{article3}
        <article eId="art_4"><num>Art. {article4_num}</num><heading>Entrata in vigore</heading>
          <paragraph eId="art_4__para_1"><num>1.</num><content><p>La presente legge entra in vigore il giorno successivo alla pubblicazione.</p></content></paragraph>
        </article>
      </chapter>
    </body>
  </act>
</akomaNtoso>"""


NIR = """<?xml version="1.0" encoding="UTF-8"?>
<NIR xmlns="http://www.normeinrete.it/nir/2.2/" xmlns:h="http://www.w3.org/HTML/1998/html4"
     xmlns:xlink="http://www.w3.org/1999/xlink" tipo="multivigente">
  <Legge>
    <meta>
      <descrittori>
        <pubblicazione tipo="GU" num="60" norm="20200310"/>
        <entratainvigore norm="20200311"/>
        <redazione id="red1" norm="20210101" nome="Normattiva"/>
        <urn valore="urn:nir:stato:legge:2020-03-01;12">urn:nir:stato:legge:2020-03-01;12</urn>
        <vigenza id="t1" inizio="20200311" fonte="ro1"/>
        <vigenza id="t2" inizio="20210601" fonte="ro2"/>
      </descrittori>
    </meta>
    <intestazione>
      <tipoDoc>LEGGE</tipoDoc> <dataDoc norm="20200301">1 marzo 2020</dataDoc>, n. <numDoc>12</numDoc>
      <titoloDoc>Norme sulla raccolta differenziata.</titoloDoc>
    </intestazione>
    <formulainiziale><h:p>La Camera dei deputati ed il Senato della Repubblica hanno approvato;</h:p></formulainiziale>
    <articolato>
      <capo id="cap1"><num>Capo I</num><rubrica>Disposizioni generali</rubrica>
        <articolo id="art1"><num>Art. 1.</num><rubrica>Oggetto</rubrica>
          <comma id="art1-com1"><num>1.</num><corpo>La presente legge disciplina la raccolta dei rifiuti.</corpo></comma>
        </articolo>
        <articolo id="art2"><num>Art. 2.</num><rubrica>Obblighi</rubrica>
          <comma id="art2-com1" iniziovigore="t2"><num>1.</num><corpo>I cittadini separano carta, vetro e plastica.</corpo></comma>
          <comma id="art2-com2"><num>2.</num><alinea>I comuni:</alinea>
            <el id="art2-com2-let-a"><num>a)</num><corpo>organizzano la raccolta, come previsto dall'<rif xlink:href="urn:nir:stato:decreto.legislativo:2006-04-03;152~art181">articolo 181 del decreto legislativo n. 152 del 2006</rif>;</corpo></el>
            <el id="art2-com2-let-b"><num>b)</num><corpo>informano i cittadini.</corpo></el>
          </comma>
        </articolo>
        <articolo id="art3"><num>Art. 3.</num><rubrica>Sanzioni</rubrica>
          <comma id="art3-com1"><num>1.</num><corpo>((ARTICOLO ABROGATO DALLA L. 5 MAGGIO 2021, N. 40))</corpo></comma>
        </articolo>
      </capo>
    </articolato>
    <formulafinale><h:p>La presente legge, munita del sigillo dello Stato, sara' inserita nella Raccolta ufficiale.</h:p></formulafinale>
  </Legge>
</NIR>"""
