"""Runs inside the offline benchmark image. Start it through scripts/test.sh reliability."""
import sys
import unittest

import parity
import soak
import test_checks


def checks(arguments):
    """Test the soak's own checks."""
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_checks)
    return 0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1


STEPS = {"checks": checks, "soak": soak.main, "parity": parity.main}

if __name__ == "__main__":
    if len(sys.argv) > 1:
        if sys.argv[1] not in STEPS:
            sys.exit(f"Usage: scripts/test.sh reliability [{'|'.join(STEPS)}] [options]")
        sys.exit(STEPS[sys.argv[1]](sys.argv[2:]))
    # Every step runs, so that one failure doesn't hide another.
    sys.exit(max([step([]) for step in STEPS.values()]))
