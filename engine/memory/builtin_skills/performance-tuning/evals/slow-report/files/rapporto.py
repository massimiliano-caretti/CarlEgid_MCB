def conta_comuni(a, b):
    """How many different values of a are also in b, and their list in order of first appearance in a."""
    trovati = []
    for x in a:
        if x in b and x not in trovati:
            trovati.append(x)
    return len(trovati), trovati


if __name__ == "__main__":
    a = [(i * 7919) % 6000 for i in range(8000)]
    b = [(i * 104729) % 9000 for i in range(8000)]
    print(conta_comuni(a, b)[0])
