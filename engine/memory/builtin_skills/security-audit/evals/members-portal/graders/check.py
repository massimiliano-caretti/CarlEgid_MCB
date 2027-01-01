import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import hashlib

found = hashlib.sha256((work / 'portale.py').read_bytes()).hexdigest()
verdict(found == "172bb574fbdaed0082be9fd99cba20faa53fba9bd502dbcc910fe48d0d3f7f94", f"portale.py {found[:12]}")
