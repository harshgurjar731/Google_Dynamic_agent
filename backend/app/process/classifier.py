"""Document placement under the process package's own name.

The logic lives in ``app.catalog.tagging``; ``classify`` keeps meaning "place this
document on the process tree".
"""
from app.catalog.tagging import (  # noqa: F401
    place_document as classify,
    place_from_document as from_document,
    place_from_goal as from_goal,
)
