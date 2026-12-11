"""Video streaming (proxied from Google Drive) and screenshot delivery, via signed URLs."""

import logging
import re
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response, StreamingResponse
from sqlalchemy import text
from starlette.background import BackgroundTask

from app import drive
from app.config import settings
from app.db import engine
from app.signing import verify

router = APIRouter(prefix="/api", tags=["media"])
log = logging.getLogger(__name__)

PASS_HEADERS = ("content-type", "content-length", "content-range", "accept-ranges", "last-modified", "etag")
# <video id>/<file> or <video id>/frames/<file>; no other folders, so no way out of the media dir.
# Images, and the dubbed audio tracks (dub-<lang>.m4a).
MEDIA_PATH = re.compile(r"^[0-9a-f-]{36}/(frames/|added/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(jpg|jpeg|png|webp|m4a)$")

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(30, read=300), follow_redirects=True)
    return _client


def _check_sig(request: Request, exp: int, sig: str, user: str | None = None) -> None:
    if not verify(request.url.path, exp, sig, user):
        raise HTTPException(403, "Link expired or invalid")


def _lookup_drive_file(video_id: UUID):
    # Short-lived connection: don't hold a DB connection for the whole stream.
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT drive_file_id, drive_resource_key FROM videos WHERE id = :id AND removed_at IS NULL"),
            {"id": video_id},
        ).first()


@router.get("/stream/{video_id}")
async def stream(video_id: UUID, request: Request, exp: int = Query(), sig: str = Query(),
                 u: str | None = Query(default=None, max_length=64)):
    _check_sig(request, exp, sig, u)
    rng = request.headers.get("range", "")
    if not rng or rng.startswith("bytes=0-"):  # once per playback, not for every range request
        log.info("stream %s for member %s from %s", video_id, u or "-",
                 request.headers.get("x-forwarded-for", request.client.host if request.client else "-"))
    row = await run_in_threadpool(_lookup_drive_file, video_id)
    if not row:
        raise HTTPException(404, "Video not found")

    upstream_req = drive.media_request(row.drive_file_id, row.drive_resource_key, request.headers.get("range"))
    upstream = await client().send(upstream_req, stream=True)
    if upstream.status_code not in (200, 206):
        body = await upstream.aread()
        await upstream.aclose()
        raise HTTPException(502, f"Google Drive returned {upstream.status_code}: {body[:200]!r}")

    headers = {k: v for k, v in upstream.headers.items() if k.lower() in PASS_HEADERS}
    headers.setdefault("accept-ranges", "bytes")
    headers["cache-control"] = "private, max-age=3600"
    return StreamingResponse(
        upstream.aiter_raw(64 * 1024),
        status_code=upstream.status_code,
        headers=headers,
        background=BackgroundTask(upstream.aclose),
    )


@router.get("/media/{path:path}")
def media(path: str, request: Request, exp: int = Query(), sig: str = Query()):
    _check_sig(request, exp, sig)
    if not MEDIA_PATH.match(path):
        raise HTTPException(404, "Not found")
    if settings.media_via_nginx:
        return Response(headers={"X-Accel-Redirect": f"/internal-media/{path}"})
    file = Path(settings.media_dir) / path
    if not file.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(file, media_type="audio/mp4" if path.endswith(".m4a") else None,
                        headers={"cache-control": "private, max-age=86400"})
