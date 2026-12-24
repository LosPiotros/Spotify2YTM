"""Spotify -> YouTube Music. Run without arguments for the GUI, or see `python main.py -h`."""

import sys

from s2y.cli import main

if __name__ == "__main__":
    sys.exit(main())
