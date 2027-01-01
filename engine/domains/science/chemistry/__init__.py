"""
Computations of the Chemistry domain agent (engine/domains/science/chemistry/agent.py). The model never computes: it
chooses the method and explains; these modules compute, and every important result carries a second, independent
check ("check") so that a disagreement is visible.

  elements.py    the periodic table (IUPAC CIAAW conventional standard atomic weights, groups, periods, blocks) and
                 the isotopes of the elements common in mass spectrometry (exact masses, abundances)
  formula.py     formulas (parentheses, hydrates, charges), molar masses and composition, equation balancing (exact
                 rational null space, checked by recounting the atoms and the charge), oxidation states by the
                 standard rules, limiting reagent and yields, exact / ion masses, isotope patterns, formulas from
                 an accurate mass (CHNOPS + halogens, RDBE and nitrogen rule)
  equilibria.py  solution equilibria: pH of any mixture of acid-base systems and strong ions by the charge balance
                 (two solvers that must agree; Davies activities optional; Kw from the temperature), speciation,
                 solubility from Ksp, buffers; simulated titration curves (acid-base, redox, precipitation,
                 complexometric) and the end point of measured curves (first / second derivative, Gran)
  stats.py       laboratory statistics: Student t, F and normal distributions (own implementation, checked against
                 tables), regression and calibration (OLS / WLS, LOD / LOQ, x0 with its uncertainty, Mandel
                 linearity test, standard addition, internal standard), outliers (Grubbs, Dixon, Cochran), t / F
                 tests, one-way ANOVA with repeatability and intermediate precision (ISO 5725), control charts,
                 Bland-Altman method comparison, GUM uncertainty budgets checked by Monte Carlo, significant figures
  physical.py    gas laws, thermochemistry (Hess, Gibbs, K, van 't Hoff), kinetics (integrated rate laws fitted to
                 data, Arrhenius), electrochemistry (cells, Nernst), colligative properties, Beer-Lambert and
                 multicomponent UV-Vis, solution preparation and dilution series, concentration units
  signals.py     measured signals: chromatograms (peaks, areas, plates, resolution, asymmetry, tailing), infrared
                 spectra (engine/formats/scientific_files/ftir.py: the IR spectroscopy CarlEgid already had), library matching of
                 spectra (correlation / hit quality index) and of MS/MS spectra (cosine on MSP / MGF libraries)
  molecules.py   structures through the free programs when installed: RDKit (in the agent's Python, sandboxed),
                 Open Babel, OPSIN (IUPAC name -> structure) and OSRA (picture -> SMILES), all offline
  pubchem.py     PubChem PUG REST (public, declared online use): properties, identifiers and GHS hazard statements
  plots.py       charts (titration curves, speciation diagrams, calibration lines, chromatograms) as PNG
"""
