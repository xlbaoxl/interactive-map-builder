#!/usr/bin/env python
"""Source-checkout entry point for mapcore.cli."""

import sys
from mapcore import cli

if __name__ == "__main__":
    raise SystemExit(cli.main())

# Preserve imports and monkeypatching for existing source-checkout callers.
sys.modules[__name__] = cli
