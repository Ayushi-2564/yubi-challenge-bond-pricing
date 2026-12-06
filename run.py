#!/usr/bin/env python3
"""Zero-install entry point.

The engine has no third-party runtime dependencies, so ``python run.py`` works on
any CPython 3.10+ interpreter with no virtualenv, no pip install and no network
access. That is the single command named in README.md.

    python run.py              # full end-to-end run (default: `run`)
    python run.py verify       # invariants only
    python run.py bench        # benchmarks only
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from yubi_bond.cli import main  # noqa: E402  (path bootstrap must come first)

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
