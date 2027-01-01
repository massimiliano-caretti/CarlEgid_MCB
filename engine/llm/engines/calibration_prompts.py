"""
What the engine calibration asks (calibration_driver.py): three kinds of request, a different question every round.

The same question asked again measures the engine's memory, not its speed: llama-server's prompt-lookup draft copied
its previous answer, so a 9B that writes 55 tokens per second was recorded at 140, and up to 354 in one request, while
Ollama, which has no such draft, was recorded as it is (measured 2026-12-28; the first round of both was right). Every
engine gets the same questions in the same order, so their medians compare.

  short   two sentences about a subject
  code    a small function
  long    one text (every paragraph of TEXTS, starting from another one each round, so no prompt cache answers for the
          engine) and a question about one paragraph of it
"""

from __future__ import annotations

KINDS = ("short", "code", "long")

SUBJECTS = ("what is a prime number", "why the sky is blue", "how a refrigerator keeps food cold", "why bread rises",
            "how a compass finds north", "what causes the tides", "why metals conduct electricity",
            "how a sundial tells the time", "what a glacier is", "why leaves change colour in autumn")

FUNCTIONS = ("returns the n-th Fibonacci number iteratively", "tells whether a string is a palindrome",
             "merges two sorted lists into one sorted list", "counts the vowels in a text",
             "converts a Roman numeral to an integer", "returns the greatest common divisor of two integers",
             "groups a list of words by their first letter", "flattens a nested list of lists",
             "finds the second largest value in a list", "transposes a matrix given as a list of rows")

TEXTS = (
    ("caches", "A cache keeps recently used data close to the processor so that the next read is fast. When it is "
               "full, an eviction policy decides which entry leaves: the least recently used, the least often used or "
               "the oldest. A write-back cache delays the writes to memory, a write-through one writes at once."),
    ("bridges", "A suspension bridge hangs its deck from cables that pass over tall towers and end in heavy anchors. "
                "The cables work in tension and the towers in compression. Long spans move in the wind, so engineers "
                "stiffen the deck and test a scale model in a tunnel before anything is built."),
    ("bees", "Honey bees tell each other where flowers are with a dance on the comb. The angle of the run stands for "
             "the direction from the sun and its length for the distance. Older workers fly out to forage, while the "
             "young ones clean cells, feed larvae and build wax."),
    ("volcanoes", "Magma rises because it is lighter than the rock around it. Runny lava flows far and builds wide, "
                  "gentle slopes; sticky lava traps gas and can explode into ash. Scientists watch small earthquakes, "
                  "the swelling of the ground and the gases that escape to warn the towns nearby."),
    ("printing", "Movable type let a printer compose a page from single metal letters, ink it and press it on paper "
                 "hundreds of times. The letters were then sorted back into their cases for the next page. Books "
                 "became cheaper, spelling grew more regular and news could travel in days instead of months."),
    ("sails", "A sail works like a wing when the boat points close to the wind: air runs faster along the curved "
              "side and the pressure there falls. The keel stops the hull from sliding sideways, so the push becomes "
              "forward motion. Straight into the wind no sail pulls, and the crew must zigzag."),
    ("cheese", "Cheese begins when acid or rennet makes milk set into curd. The curd is cut, warmed and drained: small "
               "pieces lose more whey and give a harder cheese. Salt slows bacteria and draws out water, and months "
               "in a cool cellar let enzymes break proteins into stronger flavours."),
    ("maps", "No flat map can show a round planet without some error. One projection keeps the angles, useful to steer "
             "a ship, and swells the lands near the poles. Another keeps the areas and bends the shapes. A map maker "
             "chooses which error matters least for the people who will read it."),
    ("clocks", "A pendulum swings in a time that depends on its length and hardly on how wide it swings. The escapement "
               "gives it a small push at each beat and lets the wheels advance one tooth. Heat lengthens the rod and "
               "slows the clock, so good ones join two metals that correct each other."),
    ("coral", "Coral reefs are built by tiny animals that lay down limestone cups. Algae inside them turn light into "
              "sugar and give the reef its colours. When the water stays too warm the coral expels the algae and "
              "turns white; it can recover if the sea cools within a few weeks."),
)


def of_round(index: int) -> tuple[tuple[str, str], ...]:
    """(kind, question) of a round: its own subjects (they start again after len(SUBJECTS) rounds, more than
    engines.calibration_repeats allows)."""
    at = index % len(SUBJECTS)
    text = "\n\n".join(body for _, body in (*TEXTS[at:], *TEXTS[:at]))
    return (("short", f"Answer in two sentences: {SUBJECTS[at]}?"),
            ("code", f"Write a Python function that {FUNCTIONS[at]}. Code only, no comments."),
            ("long", f"{text}\n\nIn three sentences of your own, explain only what this text says about "
                     f"{TEXTS[at][0]}."))


__all__ = ["FUNCTIONS", "KINDS", "SUBJECTS", "TEXTS", "of_round"]
