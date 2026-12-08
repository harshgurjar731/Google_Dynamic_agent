"""Cloud Storage helpers with the bucket layout every adapter uses.

Layout::

    gs://<bucket>/<workspace_id>/libraries/<lib>/<doc>/<filename>   originals
    gs://<bucket>/<workspace_id>/libraries/<lib>/<doc>.md           extracted text
    gs://<bucket>/<workspace_id>/uploads/<file_id>                  upload mirror
    gs://<bucket>/<workspace_id>/generated/<name>                   generated files
    gs://<bucket>/backups/<YYYY-MM-DD>/...                          nightly backups

Originals are written with ``if_generation_match=0`` so a retried upload never
overwrites a different document with the same id. Thin wrappers over
``google.cloud.storage``, run in threads.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional, Tuple

from app.providers.errors import AuthError, from_google_exception

logger = logging.getLogger(__name__)

_ensured: set = set()


def ws_prefix(ctx: Any) -> str:
    return getattr(ctx, "workspace_id", None) or "platform"


def library_original(ws: str, lib: str, doc: str, filename: str) -> str:
    safe = (filename or "file").replace("/", "_").replace("\\", "_")
    return f"{ws}/libraries/{lib}/{doc}/{safe}"


def library_text(ws: str, lib: str, doc: str) -> str:
    return f"{ws}/libraries/{lib}/{doc}.md"


def library_prefix(ws: str, lib: str) -> str:
    return f"{ws}/libraries/{lib}/"


def upload_mirror(ws: str, file_id: str) -> str:
    return f"{ws}/uploads/{file_id}"


def backup_prefix(date: str) -> str:
    return f"backups/{date}/"


def _split(ctx: Any, uri_or_path: str) -> Tuple[str, str]:
    if uri_or_path.startswith("gs://"):
        rest = uri_or_path[5:]
        bucket, _, path = rest.partition("/")
        return bucket, path
    return ctx.bucket, uri_or_path.lstrip("/")


def _bucket(ctx: Any, name: Optional[str] = None) -> Any:
    from app.providers.google import clients

    return clients.storage(ctx).bucket(name or ctx.bucket)


def _ensure_bucket_sync(ctx: Any) -> None:
    key = (ctx.project, ctx.bucket)
    if key in _ensured or not ctx.bucket:
        return
    from google.api_core import exceptions as core_exc

    from app.providers.google import clients

    client = clients.storage(ctx)
    try:
        bucket = client.lookup_bucket(ctx.bucket)
        if bucket is None:
            bucket = client.bucket(ctx.bucket)
            bucket.iam_configuration.uniform_bucket_level_access_enabled = True
            bucket.iam_configuration.public_access_prevention = "enforced"
            client.create_bucket(bucket, location=ctx.location)
            logger.info("created bucket %s", ctx.bucket)
    except core_exc.Forbidden as exc:
        raise AuthError(
            status=403,
            message=(
                f"The bucket {ctx.bucket} does not exist and the service account cannot create it. "
                "Create it or grant storage.buckets.create."
            ),
        ) from exc
    _ensured.add(key)


async def ensure_bucket(ctx: Any) -> None:
    try:
        await asyncio.to_thread(_ensure_bucket_sync, ctx)
    except AuthError:
        raise
    except Exception as exc:
        raise from_google_exception(exc) from exc


def _put_sync(ctx: Any, path: str, data: bytes, content_type: str, only_if_new: bool) -> str:
    _ensure_bucket_sync(ctx)
    bucket_name, obj = _split(ctx, path)
    blob = _bucket(ctx, bucket_name).blob(obj)
    kwargs = {"content_type": content_type or "application/octet-stream"}
    if only_if_new:
        kwargs["if_generation_match"] = 0
    try:
        blob.upload_from_string(data, **kwargs)
    except Exception as exc:
        from google.api_core import exceptions as core_exc

        if only_if_new and isinstance(exc, core_exc.PreconditionFailed):
            logger.info("gs://%s/%s already exists; kept the existing object", bucket_name, obj)
        else:
            raise
    return f"gs://{bucket_name}/{obj}"


async def put(ctx: Any, path: str, data: bytes, content_type: str = "application/octet-stream", only_if_new: bool = False) -> str:
    try:
        return await asyncio.to_thread(_put_sync, ctx, path, data, content_type, only_if_new)
    except AuthError:
        raise
    except Exception as exc:
        raise from_google_exception(exc) from exc


async def upload_bytes(ctx: Any, path: str, data: bytes, content_type: str) -> str:
    return await put(ctx, path, data, content_type)


async def get(ctx: Any, uri: str) -> bytes:
    def _get() -> bytes:
        bucket_name, obj = _split(ctx, uri)
        return _bucket(ctx, bucket_name).blob(obj).download_as_bytes()

    try:
        return await asyncio.to_thread(_get)
    except Exception as exc:
        raise from_google_exception(exc) from exc


async def get_text(ctx: Any, uri: str) -> str:
    return (await get(ctx, uri)).decode("utf-8", "replace")


async def exists(ctx: Any, uri: str) -> bool:
    def _exists() -> bool:
        bucket_name, obj = _split(ctx, uri)
        return _bucket(ctx, bucket_name).blob(obj).exists()

    try:
        return await asyncio.to_thread(_exists)
    except Exception as exc:
        raise from_google_exception(exc) from exc


async def delete_prefix(ctx: Any, prefix: str) -> int:
    def _delete() -> int:
        bucket_name, pre = _split(ctx, prefix)
        bucket = _bucket(ctx, bucket_name)
        n = 0
        for blob in bucket.list_blobs(prefix=pre):
            try:
                blob.delete()
                n += 1
            except Exception as exc:  # already gone
                logger.debug("delete %s skipped: %s", blob.name, exc)
        return n

    try:
        return await asyncio.to_thread(_delete)
    except Exception as exc:
        raise from_google_exception(exc) from exc


async def delete(ctx: Any, uri: str) -> None:
    def _delete() -> None:
        bucket_name, obj = _split(ctx, uri)
        try:
            _bucket(ctx, bucket_name).blob(obj).delete()
        except Exception as exc:
            from google.api_core import exceptions as core_exc

            if not isinstance(exc, core_exc.NotFound):
                raise

    try:
        await asyncio.to_thread(_delete)
    except Exception as exc:
        raise from_google_exception(exc) from exc


def put_file_sync(ctx: Any, path: str, local_file: str, content_type: str = "application/octet-stream") -> str:
    """Backups: stream a local file to GCS."""
    _ensure_bucket_sync(ctx)
    bucket_name, obj = _split(ctx, path)
    _bucket(ctx, bucket_name).blob(obj).upload_from_filename(local_file, content_type=content_type)
    return f"gs://{bucket_name}/{obj}"
