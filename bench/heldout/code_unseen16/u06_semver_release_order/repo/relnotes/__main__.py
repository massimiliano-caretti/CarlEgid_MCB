import argparse
import sys

from relnotes import changelog, tags

parser = argparse.ArgumentParser(prog="relnotes")
commands = parser.add_subparsers(dest="command", required=True)
latest = commands.add_parser("latest")
latest.add_argument("tags")
latest.add_argument("--pre", action="store_true")
log = commands.add_parser("changelog")
log.add_argument("tags")
log.add_argument("notes", nargs="?")
args = parser.parse_args()
if args.command == "latest":
    print(tags.latest(tags.read_tags(args.tags), args.pre) or "no release")
else:
    sys.stdout.write(changelog.render(tags.read_tags(args.tags), args.notes))
