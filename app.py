from __future__ import annotations

"""Project entry point.

This repository is native-only: `app.py` launches the pygame-ce implementation.
"""

from native.Blockyroids import main


if __name__ == "__main__":
    raise SystemExit(int(main() or 0))
