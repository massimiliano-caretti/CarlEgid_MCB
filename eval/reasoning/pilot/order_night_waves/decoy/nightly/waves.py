"""The obvious greedy layering (a decoy, never shown to the agent): each job, in name order, joins the first wave
with no conflict. Valid, but not the fewest waves."""


def waves(jobs: list[str], conflicts: list[tuple[str, str]]) -> list[list[str]]:
    pairs = {frozenset(pair) for pair in conflicts}
    found: list[list[str]] = []
    for job in sorted(jobs):
        wave = next((w for w in found if not any(frozenset((job, other)) in pairs for other in w)), None)
        if wave is None:
            found.append([job])
        else:
            wave.append(job)
    return found
