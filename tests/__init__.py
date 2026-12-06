"""Test package bootstrap.

``src/`` layout without an install step: putting the package root on
``sys.path`` here means ``python -m unittest discover -s tests -t .`` works from a
bare checkout with no virtualenv and no pip install.
"""

from __future__ import annotations

import pathlib
import sys

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
