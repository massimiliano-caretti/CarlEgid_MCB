"""
The method library and its structural matcher (RSN-2, switch reasoning.method_hints, OFF until the RSN-BENCH A/B).

  cards/*.json   the 15 seed methods and the gaps closed since (batching under a capacity, reuse by key, widest path)
                 as versioned data cards (library.py documents the format)
  library.py     loading and validation of the cards; the library's version
  matcher.py     the deterministic matcher: candidates by signature, every applicability condition checked,
                 misleading analogies refused with their failed conditions, one short hint for the hint slot

The solvers are the mathematical laboratory's (engine/sandbox/helpers/pylib/carlegid_math: math_lab operations, and
carlegid_math/methods.py for the ones it lacked); nothing here runs a solver.
"""
