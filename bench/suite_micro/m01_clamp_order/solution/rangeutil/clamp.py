def clamp(value, low, high):
    """value limited to the closed interval between low and high; the bounds may be given in either order."""
    if low > high:
        low, high = high, low
    if value < low:
        return low
    if value > high:
        return high
    return value
