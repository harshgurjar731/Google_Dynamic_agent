"""Moved to `app.process.validation`; this alias keeps the old import path working.

The old path resolves to the very same module object (not a copy).
"""
import sys

from app.process import validation as _moved

sys.modules[__name__] = _moved
