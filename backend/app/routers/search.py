"""Moment search: finds the exact timestamps where something is said, shown or noted.

Full-text only for now. Semantic search (pgvector) and Ask AI build on the `chunks`
table once the worker writes embeddings.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db

router = APIRouter(prefix="/api", tags=["search"])

# Plain-text markers, not <mark>: snippets include member-written notes, so the frontend
# HTML-escapes the snippet first and only then turns these markers into <mark> tags.
HEADLINE = "'StartSel=⟦, StopSel=⟧, MaxWords=30, MinWords=10, MaxFragments=1'"


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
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
        WHERE v.status = 'ready' AND v.duplicate_of IS NULL
        ORDER BY h.rank DESC
        LIMIT :limit
    """
    rows = db.execute(text(sql), {"q": q, "limit": limit}).mappings()
    return [dict(r) for r in rows]
