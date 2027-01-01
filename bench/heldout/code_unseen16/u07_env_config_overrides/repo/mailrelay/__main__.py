import argparse
import sys

from mailrelay.config import ConfigError, load

parser = argparse.ArgumentParser(prog="mailrelay")
commands = parser.add_subparsers(dest="command", required=True)
show = commands.add_parser("show", help="print the settings in use")
show.add_argument("--config")
args = parser.parse_args()
try:
    settings = load(args.config)
except ConfigError as error:
    print(f"error: {error}", file=sys.stderr)
    sys.exit(1)
for section, values in settings.items():
    for key, value in values.items():
        print(f"{section}.{key} = {value!r}")
