from fastapi import APIRouter, Depends, status
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.schemas import IngestIn
from app.services import enqueue, upsert_video

router = APIRouter(prefix="/api", tags=["ingest"])


@router.post("/ingest", status_code=status.HTTP_202_ACCEPTED)
def ingest(body: IngestIn, db: Connection = Depends(get_db), _: User = Depends(require("ingest"))):
    """Registers a Drive video and queues it for analysis. Safe to call twice."""
    video, created = upsert_video(db, **body.model_dump())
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
