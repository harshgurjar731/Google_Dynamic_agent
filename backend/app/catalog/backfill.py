"""Moved: this module is now `app.catalog.tagging`.

The old import path resolves to the very same module object (not a copy), so patches
on the old path patch the real module.
"""
import sys

from app.catalog import tagging as _moved

sys.modules[__name__] = _moved
