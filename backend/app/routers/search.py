"""Search: whole videos (title, AI summary) and the exact moments where something is said,
shown or noted.

Full-text only for now. Semantic search (pgvector) and Ask AI build on the `chunks` table.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.signing import sign_path

router = APIRouter(prefix="/api", tags=["search"])

# Plain-text markers, not <mark>: snippets include member-written notes, so the frontend
# HTML-escapes the snippet first and only then turns these markers into <mark> tags.
HEADLINE = "'StartSel=⟦, StopSel=⟧, MaxWords=30, MinWords=10, MaxFragments=1'"


VISIBLE = "v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL"


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    return {"videos": _videos(db, q), "moments": _moments(db, q, limit)}


def _videos(db: Connection, q: str, limit: int = 60) -> list[dict]:
    """Videos whose title or summary matches: whole words (any form: "explosions" finds
    "explosion"), part of the title ("chelya" finds "Chelya BOOMBOOM binsk"), or a title word
    spelled slightly differently."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        text(
            f"""
            WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq)
            SELECT v.id AS video_id, v.title, v.duration_s, v.thumbnail_path, v.posted_at,
                   s.name AS series_name,
                   CASE WHEN v.summary IS NOT NULL AND v.tsv @@ query.tsq
                        THEN ts_headline('english', v.summary, query.tsq, {HEADLINE}) END AS snippet,
                   (v.title ILIKE :like) :: int * 2
                     + ts_rank(v.tsv, query.tsq) * 4
                     + word_similarity(:q, v.title) AS rank
            FROM videos v CROSS JOIN query
            LEFT JOIN series s ON s.id = v.series_id
            WHERE {VISIBLE}
              AND (v.title ILIKE :like OR v.tsv @@ query.tsq OR :q <% v.title)
            ORDER BY rank DESC, v.posted_at DESC NULLS LAST
            LIMIT :limit
            """
        ),
        {"q": q, "like": like, "limit": limit},
    ).mappings()
    result = []
    for r in rows:
        item = dict(r)
        path = item.pop("thumbnail_path")
        item["thumbnail_url"] = sign_path(f"/api/media/{path}") if path else None
        result.append(item)
    return result


def _moments(db: Connection, q: str, limit: int) -> list[dict]:
    sql = f"""
        WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq),
        hits AS (
            SELECT s.video_id, s.start_s AS t_s, 'speech' AS kind,
                   ts_headline('english', s.text || ' ' || coalesce(s.translation, ''), query.tsq, {HEADLINE}) AS snippet,
                   ts_rank(s.tsv, query.tsq) AS rank
            FROM transcript_segments s, query WHERE s.tsv @@ query.tsq
            UNION ALL
            SELECT f.video_id, f.t_s, CASE WHEN f.has_text THEN 'screen_text' ELSE 'visual' END,
                   ts_headline('english', coalesce(f.ocr_text, '') || ' ' || coalesce(f.description, ''), query.tsq, {HEADLINE}),
                   ts_rank(f.tsv, query.tsq) * 1.1
            FROM frames f, query WHERE f.tsv @@ query.tsq
            UNION ALL
            SELECT n.video_id, n.t_s, 'note',
                   ts_headline('english', n.body, query.tsq, {HEADLINE}),
                   ts_rank(n.tsv, query.tsq)
            FROM notes n, query WHERE n.tsv @@ query.tsq
        )
        SELECT h.video_id, v.title, h.t_s, h.kind, h.snippet, h.rank
        FROM hits h JOIN videos v ON v.id = h.video_id
        WHERE {VISIBLE}
        ORDER BY h.rank DESC
        LIMIT :limit
    """
    rows = db.execute(text(sql), {"q": q, "limit": limit}).mappings()
    return [dict(r) for r in rows]
