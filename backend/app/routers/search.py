"""Search: whole videos (title, AI summary) and the exact moments where something is said,
shown or noted.

/api/search is full-text (exact words, any form). /api/search/semantic finds moments by
meaning instead, with the embeddings in the `chunks` table: "ancient flying machines" also finds
a stretch about Vimanas that never uses those words.

Each full-text search is logged in `search_log` (who, the words, how much was found) for the
admin's processing page.
"""

import logging
import threading
import time
from collections import defaultdict, deque
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import embeddings
from app.auth import User, require
from app.config import settings
from app.db import get_db
from app.signing import sign_path

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["search"])

# Cosine similarity below this is noise for bge-small (unrelated text scores around 0.4-0.5).
MIN_SIMILARITY = 0.6
PER_VIDEO = 2  # at most this many moments from one video, so one long video can't fill the list

# Plain-text markers, not <mark>: snippets include member-written notes, so the frontend
# HTML-escapes the snippet first and only then turns these markers into <mark> tags.
HEADLINE = "'StartSel=⟦, StopSel=⟧, MaxWords=30, MinWords=10, MaxFragments=1'"


VISIBLE = "v.status = 'ready' AND v.duplicate_of IS NULL AND v.removed_at IS NULL"

# Meaning search turns the query into a vector with the local model, which takes CPU on a small
# server: repeated queries come from a cache, and each member gets a limited number per minute.
_recent: dict[str, deque] = defaultdict(deque)
_recent_lock = threading.Lock()


def _check_search_rate(user: User) -> None:
    now = time.monotonic()
    with _recent_lock:
        times = _recent[user.sub]
        while times and now - times[0] > 60:
            times.popleft()
        if len(times) >= settings.semantic_searches_per_minute:
            raise HTTPException(429, "Too many searches by meaning in a minute; try again shortly.")
        times.append(now)


@lru_cache(maxsize=1024)
def _query_vector(q: str) -> str:
    return embeddings.embed_query(q)


@router.get("/search")
def search(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=30, ge=1, le=100),
    db: Connection = Depends(get_db),
    user: User = Depends(require("member")),
):
    videos, moments = _videos(db, q), _moments(db, q, limit)
    # Logged for the admin (processing page): what members look for, and what finds nothing.
    db.execute(
        text("INSERT INTO search_log (user_sub, user_name, query, videos, moments)"
             " VALUES (:sub, :name, :q, :videos, :moments)"),
        {"sub": user.sub, "name": user.name, "q": " ".join(q.split()), "videos": len(videos), "moments": len(moments)},
    )
    return {"videos": videos, "moments": moments, "topics": _topics(db, q)}


def _topics(db: Connection, q: str, limit: int = 8) -> list[dict]:
    """Topics with this name, or found by their search words ("spaceships" finds UFO)."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        text(
            """
            SELECT t.id, t.name, t.slug, t.kind, count(DISTINCT vt.video_id) AS video_count,
                   t.name ILIKE :like AS by_name
            FROM tags t JOIN video_tags vt ON vt.tag_id = t.id
            WHERE t.name ILIKE :like
               OR to_tsvector('english', coalesce(t.related, '')) @@ plainto_tsquery('english', :q)
            GROUP BY t.id
            ORDER BY by_name DESC, video_count DESC
            LIMIT :limit
            """
        ),
        {"q": q, "like": like, "limit": limit},
    ).mappings()
    return [dict(r) for r in rows]


def _videos(db: Connection, q: str, limit: int = 60) -> list[dict]:
    """Videos whose title or summary matches: whole words (any form: "explosions" finds
    "explosion"), part of the title ("chelya" finds "Chelya BOOMBOOM binsk"), or a title word
    spelled slightly differently."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute(
        text(
            f"""
            WITH query AS (SELECT websearch_to_tsquery('english', :q) AS tsq)
            SELECT v.id AS video_id, v.title, v.duration_s, v.thumbnail_path, v.posted_at, v.uploaded_on,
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
            ORDER BY rank DESC, coalesce(v.uploaded_on, v.posted_at) DESC NULLS LAST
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
                   ts_headline('english', concat_ws(' · ', f.note, f.ocr_text, f.subject, f.description, f.elements), query.tsq, {HEADLINE}),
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


@router.get("/search/semantic")
def semantic_search(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    db: Connection = Depends(get_db),
    user: User = Depends(require("member")),
):
    """Moments whose meaning is closest to the query, best first."""
    _check_search_rate(user)
    try:
        vec = _query_vector(" ".join(q.split()))
    except Exception:  # noqa: BLE001 — the model may fail to load (download, memory)
        log.exception("embedding the query failed")
        raise HTTPException(503, "Semantic search is not available right now")
    # The HNSW index returns at most ef_search rows; ask for enough to fill the list after
    # leaving out hidden videos and capping moments per video.
    db.execute(text("SET LOCAL hnsw.ef_search = 200"))
    rows = db.execute(
        text(
            f"""
            WITH nearest AS (
                SELECT c.video_id, c.source_type, c.start_s, c.text,
                       1 - (c.embedding <=> CAST(:vec AS vector)) AS similarity
                FROM chunks c
                ORDER BY c.embedding <=> CAST(:vec AS vector)
                LIMIT 200
            )
            SELECT n.video_id, v.title, v.thumbnail_path, n.source_type AS kind, n.start_s AS t_s,
                   n.text, n.similarity
            FROM nearest n JOIN videos v ON v.id = n.video_id
            WHERE {VISIBLE} AND n.similarity >= :min
            ORDER BY n.similarity DESC
            """
        ),
        {"vec": vec, "min": MIN_SIMILARITY},
    ).mappings()
    per_video: dict = {}
    hits = []
    for r in rows:
        if per_video.get(r["video_id"], 0) >= PER_VIDEO:
            continue
        per_video[r["video_id"]] = per_video.get(r["video_id"], 0) + 1
        hit = dict(r)
        path = hit.pop("thumbnail_path")
        hit["thumbnail_url"] = sign_path(f"/api/media/{path}") if path else None
        body = hit.pop("text")
        hit["snippet"] = body if len(body) <= 280 else body[:280].rsplit(" ", 1)[0] + " …"
        hit["similarity"] = round(float(hit["similarity"]), 3)
        hits.append(hit)
        if len(hits) >= limit:
            break
    return hits
