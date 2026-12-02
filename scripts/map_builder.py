#!/usr/bin/env python
"""Source-checkout entry point for mapcore.map_builder."""

import sys

if __name__ == "__main__":
    from mapcore.cli import run_builder

    raise SystemExit(run_builder(sys.argv[1:], prog="python scripts/map_builder.py"))

from mapcore import map_builder
# Preserve imports and monkeypatching for existing source-checkout callers.
sys.modules[__name__] = map_builder
