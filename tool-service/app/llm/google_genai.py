"""The Tool Service's single factory for its Gemini client (Vertex AI, platform
credentials via ADC). The Tool Service never uses workspace credentials: synthesis
runs on the platform project. A missing project raises on the first model call, so
the service still boots."""
from __future__ import annotations

import functools

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


@functools.lru_cache(maxsize=1)
def client():
    import google.auth
    from google import genai

    from app.config import settings

    if not settings.GOOGLE_CLOUD_PROJECT:
        raise RuntimeError("GOOGLE_CLOUD_PROJECT is not set")
    credentials, _ = google.auth.default(scopes=SCOPES)
    return genai.Client(vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=settings.GOOGLE_GENAI_LOCATION, credentials=credentials)


def reset() -> None:
    client.cache_clear()


def credentials_status() -> tuple[bool, str]:
    """Whether Application Default Credentials resolve, for the boot log. Never raises
    and never returns secret material (only the credential type and project)."""
    try:
        import google.auth

        credentials, project = google.auth.default(scopes=SCOPES)
        return True, f"{type(credentials).__name__} (ADC project: {project or 'unset'})"
    except Exception as e:  # noqa: BLE001 - the service starts either way
        return False, f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"
