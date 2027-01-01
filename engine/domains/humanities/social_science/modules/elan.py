"""ELAN annotation files: read, written from transcripts with speakers, turned into IRaMuTeQ corpora."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.tools import SocialElanTool

MODULE = SocialModule(
    key="elan",
    label="ELAN annotations",
    summary=("ELAN .eaf files: tiers and time-aligned annotations read, an interview transcript written as an .eaf "
             "with one tier per speaker, an .eaf turned into an IRaMuTeQ corpus"),
    programs={"ELAN": "transparent for files: the .eaf XML is read / written directly (ELAN opens the result)"},
    tools=(SocialElanTool,),
    triggers=("file eaf", "eaf file", "annotazioni ELAN", "ELAN annotations", "ELAN tiers", "tier di ELAN",
              "CHILDES"),
    files=(".eaf", ".cha"),
    examples=("trasforma la trascrizione dell'intervista in un file ELAN con un tier per parlante",
              "read the tiers of interview03.eaf"),
    file_formats=("ELAN .eaf (read / write)", "SRT / VTT transcripts with speakers (read)",
                  "CHILDES CHAT .cha (read as text)"),
    playbook="""### Module ELAN
social_elan: read an .eaf (tiers, annotations with times), write one from an SRT / VTT transcript with speakers
(linked to the media file), or turn it into an IRaMuTeQ corpus (*speaker_ variable). Speaker names are applied only
as the user confirms them.""",
)
