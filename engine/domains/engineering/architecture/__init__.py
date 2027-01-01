"""
Architecture, civil engineering and geometra computations of the "Architecture & Civil Engineering" domain agent
(engine/domains/engineering/architecture/agent.py), in CarlEgid's own process with numpy and the standard library:

  seismic      NTC 2018 §3.2 site spectra (elastic and design, horizontal and vertical), return periods, the
               Allegato B grid interpolation (when the user's grid file is installed), linear static analysis and
               modal response-spectrum analysis of shear-type buildings (CQC)
  loads        NTC 2018 ch. 2-3 combinations (ULS / SLS / seismic), imposed loads, snow, wind
  concrete     reinforced concrete sections (bending with axial force, shear with and without stirrups)
  timber       timber beams (NTC §4.4 / EC5: kmod, kdef, kh) and cross-laminated (X-LAM / CLT) panels
  geotech      bearing capacity, settlements, earth pressures (Rankine, Coulomb, Mononobe-Okabe), cantilever
               retaining walls, slope stability (Bishop / Fellenius), piles (NTC partial and correlation factors)
  physics      U-values (EN ISO 6946) with the DM 26/6/2015 reference values, Glaser (EN ISO 13788), surface
               condensation and mould, climate zones and degree-day heating energy, reverberation, mass law, the
               DPCM 5/12/1997 acoustic requirements, daylight factor, the DM 5/7/1975 dwelling checks
  urban        areas by coordinates, urban indices, DPR 138/98 commercial area, millesimal tables, stair tables,
               expense sharing, market-comparison valuation, cadastral tax values, area splitting (frazionamento)
  survey       traverses (Bowditch), levelling, polar survey and setting out, transverse Mercator on any ellipsoid,
               Gauss-Boaga (Roma40) <-> WGS84 / ETRF2000 <-> UTM (pyproj when installed, else a Helmert shift)
  quantities   computo metrico estimativo, SAL (progress payments), CPM schedules and MS Project XML
  readers      survey and model files: Leica GSI, LandXML points, RINEX headers, LAS headers, IFC summaries,
               price lists (CSV / Excel)

Every number is computed here, never by the model; results cite the norm clause they apply. These computations
never replace the qualified engineer / architect / geometra who signs and is responsible, nor the municipal or
Genio Civile authorisations: every result on a real structure or building says so (PROFESSIONAL_NOTE).
"""

from __future__ import annotations


class ArchitectureError(ValueError):
    pass


PROFESSIONAL_NOTE = ("Computed to support the design: it does not replace the qualified engineer, architect or "
                     "geometra who signs and is responsible for it, nor the municipal / Genio Civile "
                     "authorisations; the text of the norm in force prevails.")
