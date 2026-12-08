"""Moved to `app.knowledge.reference`; this alias keeps the old import path working.

The old path resolves to the very same module object, so ``mock.patch`` on the old
path patches the real module.
"""
import sys

from app.knowledge import reference as _moved

sys.modules[__name__] = _moved
