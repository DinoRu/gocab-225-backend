"""Stockage objet compatible S3 (AWS S3, Cloudflare R2, MinIO…).

Le bucket reste privé : les images sont servies via des URL signées à durée limitée,
ou via S3_PUBLIC_BASE_URL si le bucket est public / derrière un CDN.
boto3 est synchrone : chaque appel réseau passe par un thread.
"""
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.exceptions import AppException


class StorageError(AppException):
    status_code = 503
    detail = "Stockage des photos indisponible."


def _make_client(endpoint_url: str | None):
    return boto3.client(
        "s3",
        region_name=settings.S3_REGION,
        endpoint_url=endpoint_url or None,
        aws_access_key_id=settings.S3_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY or None,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if endpoint_url else "auto"},
            connect_timeout=5, read_timeout=20, retries={"max_attempts": 3},
        ),
    )


@lru_cache
def _client():
    return _make_client(settings.S3_ENDPOINT_URL)


@lru_cache
def _presign_client():
    # Les URL signées doivent viser l'hôte que verra le navigateur (ex. localhost:9000
    # alors que l'API parle à minio:9000 dans Docker). La signature est calculée localement.
    return _make_client(settings.S3_PUBLIC_ENDPOINT_URL or settings.S3_ENDPOINT_URL)


def _bucket() -> str:
    if not settings.S3_BUCKET:
        raise StorageError("Stockage S3 non configuré (S3_BUCKET manquant).")
    return settings.S3_BUCKET


async def put_object(key: str, data: bytes, content_type: str, *,
                     cache_control: str = "public, max-age=31536000, immutable") -> None:
    bucket = _bucket()
    try:
        await run_in_threadpool(
            _client().put_object,
            Bucket=bucket, Key=key, Body=data, ContentType=content_type,
            CacheControl=cache_control,
        )
    except (BotoCoreError, ClientError) as exc:
        raise StorageError(f"Échec de l'envoi vers le stockage S3 : {exc}") from exc


async def get_object(key: str) -> tuple[bytes, str]:
    """Lit un objet (fichiers privés relayés par l'API) : (contenu, type MIME)."""
    try:
        res = await run_in_threadpool(_client().get_object, Bucket=_bucket(), Key=key)
        body = await run_in_threadpool(res["Body"].read)
    except (BotoCoreError, ClientError) as exc:
        raise StorageError(f"Lecture impossible dans le stockage S3 : {exc}") from exc
    return body, res.get("ContentType") or "application/octet-stream"


async def delete_objects(keys: list[str]) -> None:
    """Suppression best-effort (un objet orphelin ne doit pas bloquer l'utilisateur)."""
    keys = [k for k in keys if k]
    if not keys or not settings.S3_BUCKET:
        return
    try:
        for i in range(0, len(keys), 1000):
            await run_in_threadpool(
                _client().delete_objects,
                Bucket=settings.S3_BUCKET,
                Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]], "Quiet": True},
            )
    except (BotoCoreError, ClientError):
        pass


def public_url(key: str) -> str:
    """URL utilisable par le navigateur (directe si bucket public, sinon signée)."""
    if settings.S3_PUBLIC_BASE_URL:
        return f"{settings.S3_PUBLIC_BASE_URL.rstrip('/')}/{key}"
    return _presign_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": _bucket(), "Key": key},
        ExpiresIn=settings.S3_PRESIGN_EXPIRES,
    )
