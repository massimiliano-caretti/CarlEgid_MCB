"""
Fitness and bodybuilding computations of the "fitness" domain agent (engine/domains/everyday/fitness/agent.py).

Every number the agent gives (one-rep maxes, loads, calories, macros, body fat, points, workload ratios, angles,
repetitions) is computed here by code; the estimates are declared as estimates in the texts the tools return.

  strength.py    estimated 1RM (Epley, Brzycki), the RPE / RIR percentage chart, the next-session load, plate rounding
  points.py      powerlifting points: Wilks (original), DOTS, IPF GL (published coefficients)
  nutrition.py   BMR (Mifflin-St Jeor, Katch-McArdle), TDEE, calorie targets and macros with safety floors
  body.py        body fat (US Navy, Jackson-Pollock 3 / 7 sites + Siri), BMI, FFMI, heart-rate zones
  load.py        the load model: acute:chronic workload ratio (rolling and EWMA) and the fitness-fatigue balance from
                 daily loads, the Garmin store when present (the Garmin agent computes its training status here too)
  exercises.py   the built-in exercise library and the optional free-exercise-db / wger data (not downloaded)
  programme.py   the programme generator (periodisation, weekly sets per muscle, RPE / RIR, deloads) + Excel / .ics
  imports.py     workout app exports (Strong, Hevy, FitNotes, generic CSV), Garmin FIT strength sets, Apple Health
                 export.xml (streamed)
  log.py         the training log store (per client), PRs, volume, charts, next-session suggestions
  pose.py        joint angles, squat depth, knee valgus, torso angle, repetition counting on pose landmarks
"""
