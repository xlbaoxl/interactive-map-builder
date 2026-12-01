#!/usr/bin/env python
"""Source-checkout entry point for mapcore.map_builder."""

import sys
from mapcore import map_builder

if __name__ == "__main__":
    raise SystemExit(map_builder.main())

# Preserve imports and monkeypatching for existing source-checkout callers.
sys.modules[__name__] = map_builder
