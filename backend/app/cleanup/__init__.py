"""The cleanup package (Settings → Cleanup): delete what the platform has accumulated, by
area or all of it, and restore a fresh-install state — the built-in seeds are restored,
and the predefined native tools and the platform's own agents are kept."""
from app.cleanup.targets import TARGETS, preview, run

__all__ = ["TARGETS", "preview", "run"]
