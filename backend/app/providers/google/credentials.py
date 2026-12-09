"""Credential text (service-account JSON key or SA email) and ambient ADC ->
``google.auth`` credentials; verification, fingerprints and project lookup.

There are no API keys: every Google call uses OAuth access tokens of a service
account. Never log the JSON or the private key; log only ``client_email`` and the
fingerprint.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
SA_EMAIL_RE = re.compile(r"^[a-z0-9-]+@[a-z0-9-]+\.iam\.gserviceaccount\.com$")

MSG_NOT_A_KEY = (
    "That does not look like a Google service-account key (paste the JSON key file, "
    "or a service-account email)."
)
MSG_REJECTED = "Google rejected this key (it is wrong, disabled or deleted)."
MSG_NO_VERTEX = (
    "The service account cannot use Vertex AI in project {project} (grant roles/aiplatform.user "
    "and enable the Vertex AI API)."
)
MSG_NO_IMPERSONATION = (
    "The platform service account cannot impersonate {email} (grant it "
    "roles/iam.serviceAccountTokenCreator on that service account)."
)
MSG_OK = "Credentials accepted by Google Cloud (project {project}, {n} models available)."


@dataclass
class CredentialCheck:
    """Shape-compatible with auth.workspace_credentials.KeyCheck."""

    ok: bool
    status: str  # valid | invalid | rate_limited | unreachable
    message: str
    models: List[str] = field(default_factory=list)
    project: Optional[str] = None


# --------------------------------------------------------------------------- parsing
def _parse_json(text: str) -> Optional[Dict[str, Any]]:
    try:
        info = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(info, dict) or info.get("type") != "service_account":
        return None
    if not all(info.get(k) for k in ("client_email", "private_key", "project_id")):
        return None
    return info


def _clean(text: Any) -> str:
    s = str(text or "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"" and not s.startswith('{"'):
        s = s[1:-1].strip()
    return s


def kind_of(text: Any) -> Optional[str]:
    """``key`` | ``email`` | ``platform`` | None."""
    s = _clean(text)
    if s == "platform":
        return "platform"
    if _parse_json(s):
        return "key"
    if SA_EMAIL_RE.match(s.lower()):
        return "email"
    return None


def project_of(text: Any) -> Optional[str]:
    s = _clean(text)
    info = _parse_json(s)
    if info:
        return info["project_id"]
    if SA_EMAIL_RE.match(s.lower()):
        return s.lower().split("@", 1)[1].split(".", 1)[0]
    return None


def fingerprint_of(text: Any) -> Optional[str]:
    s = _clean(text)
    info = _parse_json(s)
    if info:
        raw = f"{info['client_email']}|{info.get('private_key_id', '')}"
    elif SA_EMAIL_RE.match(s.lower()):
        raw = s.lower()
    else:
        return None
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- platform ADC
_platform_lock = threading.Lock()
_platform: Optional[Tuple[Any, Optional[str]]] = None


def load_platform_credentials() -> Tuple[Any, Optional[str]]:
    """ADC: key file from GOOGLE_APPLICATION_CREDENTIALS, else the metadata server."""
    global _platform
    with _platform_lock:
        if _platform is None:
            import google.auth

            creds, project = google.auth.default(scopes=SCOPES)
            _platform = (creds, project)
        return _platform


def reset_platform_credentials() -> None:
    global _platform
    with _platform_lock:
        _platform = None


def _metadata_email() -> Optional[str]:
    try:
        import httpx

        r = httpx.get(
            "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email",
            headers={"Metadata-Flavor": "Google"},
            timeout=2.0,
        )
        if r.status_code == 200:
            return r.text.strip()
    except Exception:
        return None
    return None


def platform_email() -> Optional[str]:
    path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                info = json.load(fh)
            return info.get("client_email")
        except Exception:
            return None
    try:
        creds, _ = load_platform_credentials()
        email = getattr(creds, "service_account_email", None)
        if email and email != "default":
            return email
    except Exception:
        pass
    return _metadata_email()


def platform_fingerprint() -> str:
    path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                info = json.load(fh)
            raw = f"{info.get('client_email', '')}|{info.get('private_key_id', '')}"
            return hashlib.sha256(raw.encode("utf-8")).hexdigest()
        except Exception:
            pass
    email = platform_email() or "adc"
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- building credentials
def from_text(text: Any) -> Tuple[Any, str, str]:
    """``(credentials, project, fingerprint)`` for a key JSON or an SA email.

    Raises ``ValueError(MSG_NOT_A_KEY)`` when the text is neither.
    """
    s = _clean(text)
    info = _parse_json(s)
    if info:
        from google.oauth2 import service_account

        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        return creds, info["project_id"], fingerprint_of(s) or ""
    if SA_EMAIL_RE.match(s.lower()):
        from google.auth import impersonated_credentials

        source, _ = load_platform_credentials()
        creds = impersonated_credentials.Credentials(
            source_credentials=source,
            target_principal=s.lower(),
            target_scopes=SCOPES,
            lifetime=3600,
        )
        return creds, project_of(s) or "", fingerprint_of(s) or ""
    raise ValueError(MSG_NOT_A_KEY)


# --------------------------------------------------------------------------- verification
def _refresh(creds: Any, timeout: float = 10.0) -> None:
    import google.auth.transport.requests as gat
    import requests

    session = requests.Session()
    request = gat.Request(session=session)
    orig = session.request

    def _with_timeout(*a: Any, **kw: Any) -> Any:
        kw.setdefault("timeout", timeout)
        return orig(*a, **kw)

    session.request = _with_timeout  # type: ignore[assignment]
    creds.refresh(request)


def _list_gemini_models(creds: Any, project: str) -> List[str]:
    from google import genai
    from google.genai import types

    # The publisher model list exists only on v1beta1 and on a regional endpoint.
    location = os.getenv("GOOGLE_CLOUD_LOCATION") or "us-central1"
    client = genai.Client(
        vertexai=True,
        project=project,
        location=location,
        credentials=creds,
        http_options=types.HttpOptions(api_version="v1beta1", timeout=12000),
    )
    names: List[str] = []
    for m in client.models.list(config={"page_size": 50, "query_base": True}):
        name = (getattr(m, "name", "") or "").rsplit("/", 1)[-1]
        if name.startswith("gemini"):
            names.append(name)
        if len(names) >= 200:
            break
    return names


def verify(text: Any) -> CredentialCheck:
    """Refresh a token, then list Gemini models in the key's project. Never raises."""
    s = _clean(text)
    kind = kind_of(s)
    if kind not in ("key", "email"):
        return CredentialCheck(False, "invalid", MSG_NOT_A_KEY)
    project = project_of(s) or ""
    try:
        creds, project, _fp = from_text(s)
    except Exception:
        return CredentialCheck(False, "invalid", MSG_NOT_A_KEY)
    try:
        _refresh(creds)
    except Exception as exc:
        text_exc = str(exc)
        if "invalid_grant" in text_exc or "invalid_client" in text_exc or "unauthorized_client" in text_exc:
            return CredentialCheck(False, "invalid", MSG_REJECTED, project=project)
        if kind == "email" and ("403" in text_exc or "PERMISSION_DENIED" in text_exc or "iam.serviceAccounts.getAccessToken" in text_exc):
            return CredentialCheck(False, "invalid", MSG_NO_IMPERSONATION.format(email=s.lower()), project=project)
        if "429" in text_exc:
            return CredentialCheck(False, "rate_limited", "Google is rate limiting requests; try again in a minute.", project=project)
        logger.info("credential refresh failed for %s: %s", project, type(exc).__name__)
        return CredentialCheck(False, "unreachable", "Could not reach Google to check the credentials.", project=project)
    try:
        models = _list_gemini_models(creds, project)
    except Exception as exc:
        from app.providers.errors import from_google_exception

        err = from_google_exception(exc)
        if err.status in (401, 403):
            return CredentialCheck(False, "invalid", MSG_NO_VERTEX.format(project=project), project=project)
        if err.status == 429:
            return CredentialCheck(False, "rate_limited", "Google is rate limiting requests; try again in a minute.", project=project)
        if err.status == 404:
            return CredentialCheck(False, "invalid", MSG_NO_VERTEX.format(project=project), project=project)
        return CredentialCheck(False, "unreachable", "Could not reach Vertex AI to check the credentials.", project=project)
    return CredentialCheck(True, "valid", MSG_OK.format(project=project, n=len(models)), models=models, project=project)


def same_project(old: Any, new: Any) -> Optional[bool]:
    a, b = project_of(old), project_of(new)
    if not a or not b:
        return None
    return a == b
