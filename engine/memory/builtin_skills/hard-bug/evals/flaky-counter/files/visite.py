def ultimi(nomi, quanti):
    """The last different names, the most recent first."""
    unici = set(nomi)
    return list(unici)[::-1][:quanti]
