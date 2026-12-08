"""Audio transcription with Speech-to-Text v2 (Chirp 2), Gemini audio as fallback.

Up to 60 s and 10 MB go through ``recognize`` inline; longer audio is uploaded to GCS
and sent to ``batch_recognize`` (inline result, LRO 15 min), and the temporary object
is deleted afterwards. ``TRANSCRIBE_BACKEND=gemini`` (or a Speech failure) uses
Gemini with "Transcribe this audio verbatim. Reply with the transcript only." Chirp 2
accepts language ``auto`` only in some locations; when rejected the call is retried
with ``en-US`` and the language is reported as ``unknown``. An empty transcript (no
speech) is returned as ``{text: ""}``.
"""
from __future__ import annotations

import asyncio
import io
import logging
import uuid
from typing import Any, Dict, List, Optional

from app.config import settings
from app.providers.errors import from_google_exception

logger = logging.getLogger(__name__)

INLINE_MAX_BYTES = 10 * 1024 * 1024
INLINE_MAX_SECONDS = 60.0
GEMINI_MAX_INLINE = 20 * 1024 * 1024
GEMINI_PROMPT = "Transcribe this audio verbatim. Reply with the transcript only."


def duration_seconds(data: bytes) -> Optional[float]:
    """Audio length via mutagen when installed; None when unknown."""
    try:
        import mutagen  # type: ignore

        f = mutagen.File(io.BytesIO(data))
        if f is not None and getattr(f, "info", None) is not None:
            return float(f.info.length)
    except Exception:
        return None
    return None


def _recognizer(ctx: Any) -> str:
    loc = settings.SPEECH_LOCATION or ctx.location
    return f"projects/{ctx.project}/locations/{loc}/recognizers/_"


def _config(language: Optional[str]) -> Any:
    from google.cloud import speech_v2

    return speech_v2.RecognitionConfig(
        auto_decoding_config=speech_v2.AutoDetectDecodingConfig(),
        model=settings.SPEECH_MODEL,
        language_codes=[language or "auto"],
        features=speech_v2.RecognitionFeatures(enable_automatic_punctuation=True, enable_word_time_offsets=False),
    )


def _results_to(results: Any) -> Dict[str, Any]:
    texts: List[str] = []
    segments: List[Dict[str, Any]] = []
    lang = None
    for r in results or []:
        alts = getattr(r, "alternatives", None) or []
        if not alts:
            continue
        t = (alts[0].transcript or "").strip()
        if t:
            texts.append(t)
            end = getattr(r, "result_end_offset", None)
            segments.append({"text": t, "end": end.total_seconds() if hasattr(end, "total_seconds") else None})
        lang = lang or getattr(r, "language_code", None)
    return {"text": " ".join(texts).strip(), "language": lang, "segments": segments}


def _recognize(ctx: Any, data: bytes, language: Optional[str]) -> Dict[str, Any]:
    from google.cloud import speech_v2

    from app.providers.google import clients

    req = speech_v2.RecognizeRequest(recognizer=_recognizer(ctx), config=_config(language), content=data)
    resp = clients.speech(ctx).recognize(request=req, timeout=120)
    return _results_to(resp.results)


def _batch(ctx: Any, data: bytes, mime: str, language: Optional[str]) -> Dict[str, Any]:
    from google.cloud import speech_v2

    from app.providers.google import clients, storage

    path = f"{storage.ws_prefix(ctx)}/tmp/speech/{uuid.uuid4().hex}"
    uri = storage._put_sync(ctx, path, data, mime or "application/octet-stream", False)
    try:
        req = speech_v2.BatchRecognizeRequest(
            recognizer=_recognizer(ctx),
            config=_config(language),
            files=[speech_v2.BatchRecognizeFileMetadata(uri=uri)],
            recognition_output_config=speech_v2.RecognitionOutputConfig(
                inline_response_config=speech_v2.InlineOutputConfig()
            ),
        )
        op = clients.speech(ctx).batch_recognize(request=req)
        resp = op.result(timeout=900)
        file_result = resp.results.get(uri)
        if file_result is None:
            return {"text": "", "language": None, "segments": []}
        transcript = getattr(file_result, "transcript", None) or getattr(getattr(file_result, "inline_result", None), "transcript", None)
        return _results_to(getattr(transcript, "results", None))
    finally:
        try:
            clients.storage(ctx).bucket(ctx.bucket).blob(path).delete()
        except Exception:
            pass


def _speech(ctx: Any, data: bytes, mime: str, language: Optional[str]) -> Dict[str, Any]:
    secs = duration_seconds(data)
    long_audio = len(data) > INLINE_MAX_BYTES or (secs is not None and secs > INLINE_MAX_SECONDS)

    def run(lang: Optional[str]) -> Dict[str, Any]:
        if long_audio:
            return _batch(ctx, data, mime, lang)
        try:
            return _recognize(ctx, data, lang)
        except Exception as exc:
            msg = str(exc).lower()
            if "duration" in msg or "too long" in msg or "exceeds" in msg:
                return _batch(ctx, data, mime, lang)
            raise

    try:
        out = run(language)
    except Exception as exc:
        if language is None and ("language" in str(exc).lower() or "auto" in str(exc).lower()):
            out = run("en-US")
            out["language"] = "unknown"
        else:
            raise
    out["model"] = settings.SPEECH_MODEL
    return out


async def _gemini(ctx: Any, data: bytes, mime: str, language: Optional[str]) -> Dict[str, Any]:
    from google.genai import types

    from app.providers.google import clients, storage

    tmp = None
    if len(data) <= GEMINI_MAX_INLINE:
        part = types.Part.from_bytes(data=data, mime_type=mime or "audio/wav")
    else:
        tmp = await storage.put(ctx, f"{storage.ws_prefix(ctx)}/tmp/speech/{uuid.uuid4().hex}", data, mime or "audio/wav")
        part = types.Part.from_uri(file_uri=tmp, mime_type=mime or "audio/wav")
    prompt = GEMINI_PROMPT + (f" The audio is in {language}." if language else "")
    try:
        resp = await clients.genai(ctx).aio.models.generate_content(
            model=settings.ORCHESTRATOR_MODEL,
            contents=[types.Content(role="user", parts=[part, types.Part.from_text(text=prompt)])],
            config=types.GenerateContentConfig(temperature=0, http_options=types.HttpOptions(timeout=600000)),
        )
    finally:
        if tmp:
            try:
                await storage.delete(ctx, tmp)
            except Exception:
                pass
    return {"text": (resp.text or "").strip(), "language": language, "segments": [], "model": settings.ORCHESTRATOR_MODEL}


async def transcribe(ctx: Any, audio: bytes, mime: str, language: Optional[str] = None) -> Dict[str, Any]:
    if (settings.TRANSCRIBE_BACKEND or "speech").lower() == "gemini":
        try:
            return await _gemini(ctx, audio, mime, language)
        except Exception as exc:
            raise from_google_exception(exc) from exc
    try:
        return await asyncio.to_thread(_speech, ctx, audio, mime, language)
    except Exception as exc:
        logger.warning("Speech-to-Text failed (%s); trying Gemini", type(exc).__name__)
        try:
            return await _gemini(ctx, audio, mime, language)
        except Exception:
            raise from_google_exception(exc) from exc
