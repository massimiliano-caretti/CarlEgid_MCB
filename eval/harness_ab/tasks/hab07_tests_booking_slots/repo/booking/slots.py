"""Booking slots as (start, end) pairs of minutes from midnight, end excluded."""

Slot = tuple[int, int]


def overlaps(a: Slot, b: Slot) -> bool:
    """True when the two slots share at least one minute (touching slots do not overlap)."""
    return a[0] < b[1] and b[0] < a[1]


def merge(slots: list[Slot]) -> list[Slot]:
    """The union of the slots as sorted, non-overlapping slots; touching slots are joined."""
    merged: list[Slot] = []
    for start, end in sorted(slots):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def free_between(slots: list[Slot], day_start: int, day_end: int) -> list[Slot]:
    """The free slots between day_start and day_end that no booked slot covers."""
    free: list[Slot] = []
    cursor = day_start
    for start, end in merge(slots):
        if end <= day_start or start >= day_end:
            continue
        if start > cursor:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < day_end:
        free.append((cursor, day_end))
    return free
