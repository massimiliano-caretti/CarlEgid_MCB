"""
Trial cpu-matrix (CPU lane): the Matrix channel against a real homeserver, a Conduit stand-in (scripts/trials/
standins.py, docker.io/matrixconduit/matrix-conduit:v0.10.0, about 160 MB, pulled by `plan_cpu_extra.py --prepare`),
on 127.0.0.1:8790-8796, open registration for the trial's three accounts, no federation, removed at the end.

The live check is tests/integration/trials_live/test_live_matrix.py: the access token checked, the owner's direct
room joined while pairing, the history before CarlEgid listened skipped, a group room ignored, the pairing code, a
text and a picture reaching a chat turn (a fake runner: no model), an encrypted event explained, the answer and a
picture card sent back. What it cannot show: a homeserver of another make (Synapse, Dendrite), the OAuth 2.0 sign-in
of a homeserver with the Matrix Authentication Service (its fake stays in the unit tests), end-to-end encrypted rooms
(never read by design). The channel has no default-off switch: it is configured and paired by whoever deploys it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-matrix"
TARGETS = ["tests/integration/trials_live/test_live_matrix.py"]
CHECKS: dict[str, tuple[str, ...]] = {}                  # no switch: the channel is on and needs a pairing


def main(argv: list[str] | None = None) -> int:
    args = standins.trial_parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.finish_on_sigterm()
    return standins.run_trial(TRIAL, standins.MATRIX, TARGETS, CHECKS, args.facts, args.out, python=args.python)


if __name__ == "__main__":
    sys.exit(main())
