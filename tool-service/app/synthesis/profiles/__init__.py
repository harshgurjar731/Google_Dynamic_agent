"""Purpose profiles: the tool and activity strategies behind one interface."""
from app.synthesis.profiles.activity import ActivityProfile
from app.synthesis.profiles.base import CodeProfile, ReviewDecision, RuntimePolicy
from app.synthesis.profiles.tool import ToolProfile

_PROFILES = {"tool": ToolProfile(), "activity": ActivityProfile()}


def get_profile(purpose: str | None) -> CodeProfile:
    """The profile for a purpose; an unknown purpose uses the tool profile."""
    return _PROFILES.get(purpose or "tool", _PROFILES["tool"])


__all__ = ["CodeProfile", "ToolProfile", "ActivityProfile", "ReviewDecision", "RuntimePolicy", "get_profile"]
