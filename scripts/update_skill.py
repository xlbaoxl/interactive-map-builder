#!/usr/bin/env python
"""Source-checkout entry point for mapcore.update_skill."""

import sys
from mapcore import update_skill

if __name__ == "__main__":
    raise SystemExit(update_skill.main())

# Preserve imports and monkeypatching for existing source-checkout callers.
sys.modules[__name__] = update_skill
