"""Member contributions: notes (visible to all members) and tags (visible immediately)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User, require
from app.db import get_db
from app.schemas import NoteIn, NoteUpdate, TagIn
from app.services import get_or_create_tag

router = APIRouter(prefix="/api", tags=["community"])


def _ensure_video(db: Connection, video_id: UUID) -> None:
    if not db.execute(text("SELECT 1 FROM videos WHERE id = :id AND removed_at IS NULL"), {"id": video_id}).first():
        raise HTTPException(404, "Video not found")


# ---- Notes -------------------------------------------------------------------


@router.post("/videos/{video_id}/notes", status_code=status.HTTP_201_CREATED)
def add_note(video_id: UUID, body: NoteIn, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    _ensure_video(db, video_id)
    row = db.execute(
        text(
            """
            INSERT INTO notes (video_id, t_s, body, author_sub, author_name)
            VALUES (:video_id, :t_s, :body, :sub, :name)
            RETURNING id, t_s, body, author_sub, author_name, created_at, updated_at
            """
        ),
        {"video_id": video_id, "t_s": body.t_s, "body": body.body, "sub": user.sub, "name": user.name},
    ).mappings().one()
    return dict(row)


def _own_note_or_admin(db: Connection, note_id: int, user: User) -> None:
    author = db.execute(text("SELECT author_sub FROM notes WHERE id = :id"), {"id": note_id}).scalar()
    if author is None:
        raise HTTPException(404, "Note not found")
    if author != user.sub and not user.has("admin"):
        raise HTTPException(403, "You can only change your own notes")


@router.patch("/notes/{note_id}")
def edit_note(note_id: int, body: NoteUpdate, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    _own_note_or_admin(db, note_id, user)
    row = db.execute(
        text(
            """
            UPDATE notes SET body = :body, updated_at = now() WHERE id = :id
            RETURNING id, t_s, body, author_sub, author_name, created_at, updated_at
            """
        ),
        {"id": note_id, "body": body.body},
    ).mappings().one()
    return dict(row)


@router.delete("/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(note_id: int, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    _own_note_or_admin(db, note_id, user)
    db.execute(text("DELETE FROM notes WHERE id = :id"), {"id": note_id})


# ---- Tags --------------------------------------------------------------------


@router.get("/tags")
def list_tags(
    q: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=5000),
    db: Connection = Depends(get_db),
    _: User = Depends(require("member")),
):
    rows = db.execute(
        text(
            """
            SELECT t.id, t.name, t.slug, t.kind, count(DISTINCT vt.video_id) AS video_count
            FROM tags t LEFT JOIN video_tags vt ON vt.tag_id = t.id
            WHERE CAST(:q AS text) IS NULL
               OR t.name ILIKE '%' || CAST(:q AS text) || '%'
               OR similarity(t.name, CAST(:q AS text)) > 0.3
            GROUP BY t.id
            ORDER BY video_count DESC, t.name
            LIMIT :limit
            """
        ),
        {"q": q, "limit": limit},
    ).mappings()
    return [dict(r) for r in rows]


@router.post("/videos/{video_id}/tags", status_code=status.HTTP_201_CREATED)
def add_tag(video_id: UUID, body: TagIn, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    _ensure_video(db, video_id)
    try:
        tag = get_or_create_tag(db, body.name, body.kind)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.execute(
        text(
            """
            INSERT INTO video_tags (video_id, tag_id, source, t_s, created_by, created_by_name)
            VALUES (:video_id, :tag_id, 'member', :t_s, :sub, :name)
            ON CONFLICT (video_id, tag_id, source) DO NOTHING
            """
        ),
        {"video_id": video_id, "tag_id": tag["id"], "t_s": body.t_s, "sub": user.sub, "name": user.name},
    )
    return tag


@router.delete("/videos/{video_id}/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_tag(
    video_id: UUID,
    tag_id: int,
    source: str = Query(default="member", pattern="^(member|ai)$"),
    db: Connection = Depends(get_db),
    user: User = Depends(require("member")),
):
    """Members remove member tags they added; admins can remove any tag, including AI tags."""
    row = db.execute(
        text("SELECT id, created_by FROM video_tags WHERE video_id = :v AND tag_id = :t AND source = :s"),
        {"v": video_id, "t": tag_id, "s": source},
    ).first()
    if not row:
        raise HTTPException(404, "Tag not on this video")
    if not user.has("admin") and (source != "member" or row.created_by != user.sub):
        raise HTTPException(403, "You can only remove tags you added")
    db.execute(text("DELETE FROM video_tags WHERE id = :id"), {"id": row.id})
