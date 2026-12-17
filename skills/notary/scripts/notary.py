#!/usr/bin/env python3
"""notary command line entry point.

Run with an isolated interpreter, for example:
    python3 -I <skill-dir>/scripts/notary.py verify --repo . --criteria criteria.md --summary summary.md
"""

import os
import sys

if sys.version_info < (3, 10):
    sys.stderr.write("notary: error: Python 3.10 or newer is required (found %d.%d)\n" % sys.version_info[:2])
    sys.exit(2)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from notary_lib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
