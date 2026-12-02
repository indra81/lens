from fastapi import APIRouter, Depends, status
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.schemas import IngestIn
from app.services import enqueue, get_or_create_series, parse_episode, upsert_video

router = APIRouter(prefix="/api", tags=["ingest"])


@router.post("/ingest", status_code=status.HTTP_202_ACCEPTED)
def ingest(body: IngestIn, db: Connection = Depends(get_db), _: User = Depends(require("ingest"))):
    """Registers a Drive video and queues it for analysis. Safe to call twice."""
    fields = body.model_dump(exclude={"series_name", "series_folder_id"})
    if body.series_name:
        fields["series_id"] = get_or_create_series(db, body.series_name, body.series_folder_id)
        fields["episode"] = parse_episode(body.title or "")
    video, created = upsert_video(db, **fields)
    queued = False
    if video["duplicate_of"] is None and video["status"] in ("pending", "failed"):
        queued = enqueue(db, video["id"])
    return {
        "video_id": str(video["id"]),
        "created": created,
        "queued": queued,
        "duplicate_of": str(video["duplicate_of"]) if video["duplicate_of"] else None,
        "status": video["status"],
    }
