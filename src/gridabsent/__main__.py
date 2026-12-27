"""Allow ``python -m gridabsent``."""

import sys

from gridabsent.cli import main

if __name__ == "__main__":
    sys.exit(main())
