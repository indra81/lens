"""The timeline: dates mentioned in videos (video_dates), browsable from millennia down to years."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api", tags=["timeline"])

VISIBLE = "v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL"
# Bucket sizes for the chart, coarse to fine; the finest giving at most MAX_BUCKETS is used.
BUCKET_SIZES = (1000, 500, 100, 50, 10, 5, 1)
MAX_BUCKETS = 60
DEFAULT_FROM = -3000  # older dates (prehistory, "13,000 years ago") are a link away


def _media_url(path: str | None) -> str | None:
    return sign_path(f"/api/media/{path}") if path else None


def bucket_size(year_from: int, year_to: int) -> int:
    span = max(1, year_to - year_from + 1)
    return next((s for s in reversed(BUCKET_SIZES) if span / s <= MAX_BUCKETS), BUCKET_SIZES[0])


@router.get("/timeline")
def timeline(
    year_from: int | None = Query(default=None, alias="from", description="first year; negative for BC"),
    year_to: int | None = Query(default=None, alias="to", description="last year"),
    tag: str | None = Query(default=None, max_length=120, description="only videos with this tag (slug)"),
    limit: int = Query(default=300, ge=1, le=1000),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    tag_filter = (
        " AND EXISTS (SELECT 1 FROM video_tags vt JOIN tags t ON t.id = vt.tag_id"
        " WHERE vt.video_id = v.id AND t.slug = :tag)" if tag else ""
    )
    p: dict = {"tag": tag}
    bounds = db.execute(
        text(f"SELECT min(d.year_from), max(d.year_to) FROM video_dates d JOIN videos v ON v.id = d.video_id"
             f" WHERE {VISIBLE}{tag_filter}"),
        p,
    ).one()
    lo = year_from if year_from is not None else max(DEFAULT_FROM, bounds[0] or DEFAULT_FROM)
    hi = year_to if year_to is not None else max(bounds[1] or date.today().year, lo)
    p |= {"lo": lo, "hi": hi}
    # A date belongs to the range when its years overlap it; on the chart it counts where it starts.
    where = f"{VISIBLE}{tag_filter} AND d.year_to >= :lo AND d.year_from <= :hi"
    size = bucket_size(lo, hi)
    buckets = [
        {"start": r[0], "end": r[0] + size - 1, "count": r[1]}
        for r in db.execute(
            text(
                f"SELECT floor(greatest(d.year_from, :lo)::numeric / :size)::int * :size AS b, count(*)"
                f" FROM video_dates d JOIN videos v ON v.id = d.video_id WHERE {where} GROUP BY b ORDER BY b"
            ),
            p | {"size": size},
        ).all()
    ]
    rows = db.execute(
        text(
            f"""
            SELECT d.id, d.year_from, d.year_to, d.month, d.day, d.precision, d.label, d.event, d.t_s,
                   v.id AS video_id, v.title, v.thumbnail_path
            FROM video_dates d JOIN videos v ON v.id = d.video_id
            WHERE {where}
            ORDER BY d.year_from, d.month NULLS FIRST, d.day NULLS FIRST, d.year_to, v.title
            LIMIT :limit
            """
        ),
        p | {"limit": limit},
    ).mappings()
    entries = []
    for r in rows:
        e = dict(r)
        e["thumbnail_url"] = _media_url(e.pop("thumbnail_path"))
        entries.append(e)
    counts = db.execute(
        text(
            f"SELECT count(*), count(DISTINCT v.id),"
            f" (SELECT count(*) FROM video_dates d JOIN videos v ON v.id = d.video_id"
            f"  WHERE {VISIBLE}{tag_filter} AND d.year_to < :lo)"
            f" FROM video_dates d JOIN videos v ON v.id = d.video_id WHERE {where}"
        ),
        p,
    ).one()
    return {
        "from": lo,
        "to": hi,
        "bucket_size": size,
        "buckets": buckets,
        "entries": entries,
        "total": counts[0],
        "videos": counts[1],
        "older": counts[2],  # dates before the range (shown as "N older dates")
        "earliest": bounds[0],
        "latest": bounds[1],
    }


@router.get("/videos/{video_id}/dates")
def video_dates(video_id: UUID, db: Connection = Depends(get_db), _: User = Depends(require("member"))):
    rows = db.execute(
        text(
            "SELECT id, year_from, year_to, month, day, precision, label, event, t_s FROM video_dates"
            " WHERE video_id = :id ORDER BY year_from, month NULLS FIRST, day NULLS FIRST, year_to"
        ),
        {"id": video_id},
    ).mappings()
    return [dict(r) for r in rows]
