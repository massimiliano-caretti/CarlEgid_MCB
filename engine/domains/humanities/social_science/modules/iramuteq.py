"""IRaMuTeQ-like text analysis: corpora, textometry, Reinert classification (rainette), IRaMuTeQ result folders."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.modules.deps import R_JSONLITE, R_QUANTEDA, R_RAINETTE, R_XPLORTEXT, RSCRIPT
from engine.domains.humanities.social_science.tools import (SocialCorpusTool, SocialIramuteqResultsTool, SocialReinertTool,
                                              SocialTextAnalysisTool)

MODULE = SocialModule(
    key="iramuteq",
    label="IRaMuTeQ-like text analysis",
    summary=("corpora in IRaMuTeQ format (built from tables, documents, transcripts; checked, anonymised), "
             "textometry (lexicon, specificities, concordances, repeated segments) and the Reinert classification"),
    programs={
        "IRaMuTeQ": "partial: GUI program; its corpus format is read / written and its analyses (statistics, "
                    "specificities, Reinert via rainette) run here; its result folders are read",
        "ALCESTE": "partial: commercial GUI; the Reinert method it introduced runs with rainette",
        "KH Coder": "partial: GUI only; the same text mining (frequencies, specificities, co-occurrences via R)",
        "TXM / Lexico": "partial: GUI tools; textometry equivalents (specificities, concordances, segments, "
                        "Xplortext textual CA)",
        "Voyant Tools": "partial: the same views (frequencies, contexts) produced locally",
    },
    tools=(SocialCorpusTool, SocialTextAnalysisTool, SocialReinertTool, SocialIramuteqResultsTool),
    registered_tools=("transcribe_audio", "subtitles"),
    triggers=(
        "iramuteq", "reinert", "metodo reinert", "reinert method", "alceste", "rainette", "classificazione "
        "gerarchica discendente", "descending hierarchical classification", "analisi testuale", "textual analysis",
        "statistica testuale", "textual statistics", "lessicometria", "lexicometry", "testometria", "textometry",
        "analisi delle specificità", "specificities", "segmenti ripetuti", "repeated segments", "concordanze",
        "corpus testuale", "textual corpus", "corpus iramuteq", "kh coder", "Xplortext", "Voyant Tools",
        "re:\\bTXM\\b", "Lexico 5", "interviste qualitative", "qualitative interviews", "focus group",
        "trascrizioni delle interviste", "interview transcripts", "domande aperte", "open-ended questions",
        "analisi del contenuto", "content analysis",
    ),
    files=("*.ira",),
    examples=(
        "fai una classificazione Reinert del corpus delle interviste come IRaMuTeQ",
        "build an IRaMuTeQ corpus from the open answers of the questionnaire with sex and age as variables",
    ),
    dependencies=(RSCRIPT, R_JSONLITE, R_RAINETTE, R_QUANTEDA, R_XPLORTEXT),
    file_formats=("IRaMuTeQ corpora (.txt with **** lines; read / write)", "IRaMuTeQ result folders (read)",
                  "transcripts SRT / VTT / 'Name: words' text (read)", "DOCX / ODT / PDF / TXT documents (read)"),
    playbook="""### Module IRaMuTeQ (text analysis)
1. Corpus first: social_corpus builds it (from_table / from_documents / from_transcript), then
   social_text_analysis action=check; fix every error (clean) before analysing. Anonymise before sharing: names ->
   pseudonyms, the mapping file stays apart (privacy reminder to the user).
2. Describe: lexicon (occurrences, forms, hapax), then specificities per starred variable, concordances of the
   key forms, repeated segments. Forms are not lemmatised: say so.
3. Reinert: social_reinert (rainette, fixed seed, double classification for stability). Report the classes with %
   of segments, their top terms (chi2), typical segments, the variables over-represented (v-test), and the
   stability (share of segments kept). Name each class from its terms AND segments, quoting the evidence; never
   from intuition. Unclassified segments are normal: give the share.
4. IRaMuTeQ itself is not needed: the corpus written here opens in IRaMuTeQ if the user wants to cross-check.""",
)
