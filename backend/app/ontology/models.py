"""Moved to ``app.catalog.models``; this alias keeps the old import path working.

The old path resolves to the very same module object, so SQLAlchemy models are not
declared twice and ``mock.patch`` on the old path patches the real module.
"""
import sys

from app.catalog import models as _moved

sys.modules[__name__] = _moved
