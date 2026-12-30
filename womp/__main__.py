"""Entry point for `python -m womp` and for the single-file womp.pyz."""

import sys

from womp.cli import main

if __name__ == "__main__":
    sys.exit(main())
