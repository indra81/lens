"""Member contributions: notes (visible to all members), tags (visible immediately) and
screenshots of moments the analysis missed."""

import base64
import binascii
import io
import secrets
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from PIL import Image, UnidentifiedImageError
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit
from app.auth import User, require
from app.db import get_db
from app.config import settings
from app.schemas import FrameIn, NoteIn, NoteUpdate, TagIn
from app.services import enqueue, get_or_create_tag
from app.signing import sign_path

router = APIRouter(prefix="/api", tags=["community"])


def _ensure_video(db: Connection, video_id: UUID) -> None:
    if not db.execute(text("SELECT 1 FROM videos WHERE id = :id AND removed_at IS NULL"), {"id": video_id}).first():
        raise HTTPException(404, "Video not found")


# ---- Screenshots --------------------------------------------------------------

SHOT_WIDTH = 1280          # as the analysis's own screenshots
MAX_ADDED_PER_VIDEO = 60


def _decode_image(data_url: str) -> Image.Image:
    head, _, b64 = data_url.partition(",")
    if head not in ("data:image/jpeg;base64", "data:image/png;base64"):
        raise HTTPException(422, "The screenshot must be a JPEG or PNG")
    try:
        img = Image.open(io.BytesIO(base64.b64decode(b64, validate=True)))
        if img.format not in ("JPEG", "PNG") or img.width * img.height > 40_000_000:
            raise HTTPException(422, "The screenshot must be a JPEG or PNG")
        img.load()
    except (binascii.Error, UnidentifiedImageError, OSError) as exc:
        raise HTTPException(422, "That is not a readable image") from exc
    return img


@router.post("/videos/{video_id}/frames", status_code=status.HTTP_201_CREATED)
def add_frame(video_id: UUID, body: FrameIn, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    """Stores a screenshot a member took from the player (re-encoded, so only pixels are kept)
    and queues its Gemini description; it shows on the video page and in search."""
    _ensure_video(db, video_id)
    added = db.execute(text("SELECT count(*) FROM frames WHERE video_id = :id AND source = 'member'"),
                       {"id": video_id}).scalar()
    if added >= MAX_ADDED_PER_VIDEO:
        raise HTTPException(409, f"This video already has {MAX_ADDED_PER_VIDEO} added screenshots")
    img = _decode_image(body.image).convert("RGB")
    if img.width > SHOT_WIDTH:
        img = img.resize((SHOT_WIDTH, round(img.height * SHOT_WIDTH / img.width)), Image.LANCZOS)
    rel = f"{video_id}/added/{body.t_s:08.1f}-{secrets.token_hex(4)}.jpg"
    file = Path(settings.media_dir) / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    img.save(file, "JPEG", quality=85)
    note = " ".join((body.note or "").split()) or None
    row = db.execute(
        text(
            """
            INSERT INTO frames (video_id, t_s, has_text, screenshot_path, source, note, added_by,
                                added_by_name, added_at)
            VALUES (:id, :t, false, :path, 'member', :note, :sub, :name, now())
            RETURNING id
            """
        ),
        {"id": video_id, "t": body.t_s, "path": rel, "note": note, "sub": user.sub, "name": user.name},
    ).scalar_one()
    title = db.execute(text("SELECT title FROM videos WHERE id = :id"), {"id": video_id}).scalar()
    audit.record(db, user, "frame.add", f"{title} at {int(body.t_s) // 60}:{int(body.t_s) % 60:02d}",
                 video_id=video_id, frame_id=row, note=note)
    enqueue(db, video_id, kind="describe")
    return {"id": row, "screenshot_url": sign_path(f"/api/media/{rel}")}


@router.delete("/videos/{video_id}/frames/{frame_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_frame(video_id: UUID, frame_id: int, db: Connection = Depends(get_db),
                 user: User = Depends(require("member"))):
    """An added screenshot, removed by the member who added it or an admin."""
    f = db.execute(
        text("SELECT f.t_s, f.screenshot_path, f.added_by, f.note, v.title FROM frames f"
             " JOIN videos v ON v.id = f.video_id"
             " WHERE f.id = :fid AND f.video_id = :vid AND f.source = 'member'"),
        {"fid": frame_id, "vid": video_id},
    ).first()
    if f is None:
        raise HTTPException(404, "Screenshot not found")
    if f.added_by != user.sub and not user.has("admin"):
        raise HTTPException(403, "You can only remove screenshots you added")
    audit.record(db, user, "frame.remove", f"{f.title} at {int(f.t_s) // 60}:{int(f.t_s) % 60:02d}",
                 video_id=video_id, frame_id=frame_id, note=f.note)
    db.execute(text("DELETE FROM frames WHERE id = :id"), {"id": frame_id})
    (Path(settings.media_dir) / f.screenshot_path).unlink(missing_ok=True)
    enqueue(db, video_id, kind="describe")  # embeddings again, without it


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


def _own_note_or_admin(db: Connection, note_id: int, user: User):
    """The note, if `user` may change it: their own, or any note for admins."""
    note = db.execute(
        text("SELECT n.author_sub, n.author_name, n.body, n.video_id, v.title FROM notes n"
             " JOIN videos v ON v.id = n.video_id WHERE n.id = :id"),
        {"id": note_id},
    ).first()
    if note is None:
        raise HTTPException(404, "Note not found")
    if note.author_sub != user.sub and not user.has("admin"):
        raise HTTPException(403, "You can only change your own notes")
    return note


def _audit_note(db: Connection, user: User, note, action: str, **extra) -> None:
    """Admins changing someone else's note go in the audit log, with the text as it was."""
    if note.author_sub != user.sub:
        audit.record(db, user, action, f"note by {note.author_name} on \"{note.title}\"",
                     video_id=note.video_id, author=note.author_name, body=note.body, **extra)


@router.patch("/notes/{note_id}")
def edit_note(note_id: int, body: NoteUpdate, db: Connection = Depends(get_db), user: User = Depends(require("member"))):
    note = _own_note_or_admin(db, note_id, user)
    _audit_note(db, user, note, "note.edit", new_body=body.body)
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
    note = _own_note_or_admin(db, note_id, user)
    _audit_note(db, user, note, "note.delete")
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
            SELECT t.id, t.name, t.slug, t.kind, t.related, count(DISTINCT vt.video_id) AS video_count
            FROM tags t LEFT JOIN video_tags vt ON vt.tag_id = t.id
            WHERE CAST(:q AS text) IS NULL
               OR t.name ILIKE '%' || CAST(:q AS text) || '%'
               OR similarity(t.name, CAST(:q AS text)) > 0.3
               OR to_tsvector('english', coalesce(t.related, '')) @@ plainto_tsquery('english', CAST(:q AS text))
            GROUP BY t.id
            ORDER BY (CAST(:q AS text) IS NOT NULL AND t.name ILIKE '%' || CAST(:q AS text) || '%') DESC,
                     video_count DESC, t.name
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
        text("SELECT vt.id, vt.created_by, vt.created_by_name, t.name, v.title FROM video_tags vt"
             " JOIN tags t ON t.id = vt.tag_id JOIN videos v ON v.id = vt.video_id"
             " WHERE vt.video_id = :v AND vt.tag_id = :t AND vt.source = :s"),
        {"v": video_id, "t": tag_id, "s": source},
    ).first()
    if not row:
        raise HTTPException(404, "Tag not on this video")
    own = source == "member" and row.created_by == user.sub
    if not user.has("admin") and not own:
        raise HTTPException(403, "You can only remove tags you added")
    if not own:
        audit.record(db, user, "tag.remove", f"\"{row.name}\" from \"{row.title}\"",
                     video_id=video_id, tag_id=tag_id, source=source, added_by=row.created_by_name)
    db.execute(text("DELETE FROM video_tags WHERE id = :id"), {"id": row.id})
