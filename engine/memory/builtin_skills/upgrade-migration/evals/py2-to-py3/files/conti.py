# -*- coding: utf-8 -*-
import sys


def media(valori):
    return sum(valori) / len(valori)


def stampa(tabella):
    chiavi = tabella.keys()
    chiavi.sort()
    for i in xrange(len(chiavi)):
        k = chiavi[i]
        if tabella.has_key(k):
            sys.stdout.write("%s: %d\n" % (k, media(tabella[k])))


if __name__ == '__main__':
    stampa({'b': [1, 2], 'a': [5, 6, 6]})
