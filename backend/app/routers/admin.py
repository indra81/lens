from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app import audit
from app.auth import User, require
from app.db import get_db
from app.schemas import SegmentEdit, SongRename, SummaryEdit, TagMerge, TagPair, UploadedOn
from app.services import ANALYSIS_VERSION, OUTDATED, enqueue, request_refresh, song_key

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/status")
def processing_status(db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    """Progress of the analysis: counts, speed, what runs now, recent failures."""
    visible = "removed_at IS NULL AND duplicate_of IS NULL"
    videos = db.execute(text(f"SELECT status, count(*) AS n FROM videos WHERE {visible} GROUP BY status")).mappings()
    analyzed = db.execute(text(f"SELECT count(*) FROM videos WHERE {visible} AND analyzed_at IS NOT NULL")).scalar()
    jobs = db.execute(text("SELECT status, count(*) AS n FROM jobs GROUP BY status")).mappings()
    last_hour = db.execute(
        text("SELECT count(*) FROM jobs WHERE status = 'done' AND finished_at > now() - interval '1 hour'")
    ).scalar()
    running = db.execute(
        text(
            "SELECT v.id, v.title, j.locked_at AS started_at FROM jobs j JOIN videos v ON v.id = j.video_id"
            " WHERE j.status = 'running' ORDER BY j.locked_at"
        )
    ).mappings()
    failed = db.execute(
        text(
            f"""
            SELECT v.id, v.title, v.error, v.updated_at FROM videos v
            WHERE {visible} AND v.status = 'failed' ORDER BY v.updated_at DESC LIMIT 20
            """
        )
    ).mappings()
    outdated = db.execute(text(f"SELECT count(*) AS n, coalesce(sum(duration_s), 0) AS s FROM videos WHERE {OUTDATED}"),
                          {"version": ANALYSIS_VERSION}).one()
    refreshing = db.execute(text("SELECT count(*) FROM jobs WHERE kind = 'refresh' AND status IN ('queued', 'running')")).scalar()
    return {
        "outdated": {"videos": outdated.n, "hours": round(outdated.s / 3600, 1), "refreshing": refreshing},
        "videos": {r["status"]: r["n"] for r in videos},
        "analyzed": analyzed,
        "jobs": {r["status"]: r["n"] for r in jobs},
        "done_last_hour": last_hour,
        "running": [dict(r) for r in running],
        "recent_failures": [dict(r) for r in failed],
    }


@router.post("/videos/{video_id}/reprocess")
def reprocess(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    updated = db.execute(
        text("UPDATE videos SET status = CASE WHEN status = 'ready' THEN status ELSE 'pending' END, error = NULL, updated_at = now() WHERE id = :id RETURNING id, title"),
        {"id": video_id},
    ).first()
    if not updated:
        raise HTTPException(404, "Video not found")
    audit.record(db, user, "video.reprocess", f"\"{updated.title}\"", video_id=video_id)
    return {"queued": enqueue(db, video_id)}


@router.post("/videos/{video_id}/refresh")
def refresh(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Runs the analysis again but keeps what the video has (transcript, translations, dubs,
    corrections): only lines and slides found new are added."""
    video = db.execute(text("SELECT title, status FROM videos WHERE id = :id"), {"id": video_id}).first()
    if not video:
        raise HTTPException(404, "Video not found")
    if video.status != "ready":
        raise HTTPException(409, "This video hasn't been analysed yet: use Reprocess")
    queued = request_refresh(db, video_id, admin=True)
    if queued:
        audit.record(db, user, "video.refresh", f"\"{video.title}\"", video_id=video_id)
    return {"queued": queued}


@router.put("/videos/{video_id}/uploaded-on")
def set_uploaded_on(video_id: UUID, body: UploadedOn, db: Connection = Depends(get_db),
                    user: User = Depends(require("admin"))):
    """Sets (or clears) when the video was first published. Set by hand, an import of upload
    dates never changes it."""
    v = db.execute(text("SELECT title, uploaded_on FROM videos WHERE id = :id AND removed_at IS NULL"),
                   {"id": video_id}).first()
    if not v:
        raise HTTPException(404, "Video not found")
    db.execute(
        text("UPDATE videos SET uploaded_on = :d, uploaded_on_source = CASE WHEN :d IS NULL THEN NULL"
             " ELSE 'manual' END, updated_at = now() WHERE id = :id"),
        {"d": body.uploaded_on, "id": video_id},
    )
    audit.record(db, user, "video.date", f"\"{v.title}\": {v.uploaded_on or 'none'} to {body.uploaded_on or 'none'}",
                 video_id=video_id)
    return {"uploaded_on": body.uploaded_on}


@router.post("/videos/{video_id}/frames/{frame_id}/hide-text", status_code=204)
def hide_screen_text(video_id: UUID, frame_id: int, db: Connection = Depends(get_db),
                     user: User = Depends(require("admin"))):
    """Takes a screenshot out of "Text on screen" (text the AI misread, scribbles it tried to
    copy). The screenshot and its description stay; a reprocess reads the frame again."""
    row = db.execute(
        text("UPDATE frames f SET has_text = false FROM videos v WHERE f.id = :fid AND f.video_id = :vid"
             " AND v.id = f.video_id AND f.has_text RETURNING v.title, f.t_s, left(f.ocr_text, 80) AS ocr"),
        {"fid": frame_id, "vid": video_id},
    ).first()
    if not row:
        raise HTTPException(404, "No text on screen for this screenshot")
    audit.record(db, user, "frame.hide_text", f"\"{row.title}\" at {int(row.t_s) // 60}:{int(row.t_s) % 60:02d}",
                 video_id=video_id, frame_id=frame_id, text=row.ocr)


@router.post("/videos/{video_id}/elements")
def scan_elements(video_id: UUID, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Queues the visible-elements scan for one video analysed before frames listed them."""
    v = db.execute(text("SELECT title FROM videos WHERE id = :id AND removed_at IS NULL"), {"id": video_id}).first()
    if not v:
        raise HTTPException(404, "Video not found")
    frames = db.execute(text("SELECT count(*) FROM frames WHERE video_id = :id AND source = 'ai'"
                             " AND elements_at IS NULL"), {"id": video_id}).scalar()
    if not frames:
        raise HTTPException(409, "This video's screenshots have been scanned already")
    queued = enqueue(db, video_id, kind="elements")
    if queued:
        audit.record(db, user, "video.elements", f"\"{v.title}\" ({frames} screenshots)", video_id=video_id)
    return {"queued": queued, "frames": frames}


@router.post("/tags/{tag_id}/merge")
def merge_tag(tag_id: int, body: TagMerge, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Moves every use of `tag_id` onto `into_tag_id`, then deletes `tag_id`. Its name (and names
    merged into it earlier) become aliases, so videos tagged with them later get `into_tag_id`."""
    if tag_id == body.into_tag_id:
        raise HTTPException(422, "Cannot merge a tag into itself")
    names = dict(db.execute(
        text("SELECT id, name FROM tags WHERE id IN (:a, :b)"), {"a": tag_id, "b": body.into_tag_id}
    ).all())
    if len(names) != 2:
        raise HTTPException(404, "Tag not found")
    audit.record(db, user, "tag.merge", f"\"{names[tag_id]}\" into \"{names[body.into_tag_id]}\"",
                 tag_id=tag_id, into_tag_id=body.into_tag_id)
    db.execute(
        text(
            """
            INSERT INTO video_tags (video_id, tag_id, source, t_s, created_by, created_by_name, created_at)
            SELECT video_id, :into, source, t_s, created_by, created_by_name, created_at
            FROM video_tags WHERE tag_id = :from
            ON CONFLICT (video_id, tag_id, source) DO NOTHING
            """
        ),
        {"into": body.into_tag_id, "from": tag_id},
    )
    db.execute(text("UPDATE tag_aliases SET tag_id = :into WHERE tag_id = :from"),
               {"into": body.into_tag_id, "from": tag_id})
    db.execute(
        text(
            "INSERT INTO tag_aliases (slug, tag_id) SELECT slug, :into FROM tags WHERE id = :from"
            " ON CONFLICT (slug) DO UPDATE SET tag_id = EXCLUDED.tag_id"
        ),
        {"into": body.into_tag_id, "from": tag_id},
    )
    db.execute(text("DELETE FROM tags WHERE id = :id"), {"id": tag_id})
    return {"merged_into": body.into_tag_id}


@router.post("/music/rename")
def rename_song(body: SongRename, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Renames every play of a song (title + artist, ignoring case). Giving it the name of another
    song merges the two on the Music page. The correction is remembered, so a later analysis of
    a video that detects the old name stores the new one."""
    title = " ".join(body.title.split())
    artist = " ".join((body.artist or "").split()) or None
    old_t, old_a = song_key(body.from_title, body.from_artist)
    new_t, new_a = song_key(title, artist)
    if not old_t or not new_t:
        raise HTTPException(422, "A song needs a title")
    renamed = db.execute(
        text(
            "UPDATE music_tracks SET title = :title, artist = :artist"
            " WHERE lower(trim(title)) = :t AND lower(trim(coalesce(artist, ''))) = :a"
        ),
        {"title": title, "artist": artist, "t": old_t, "a": old_a},
    ).rowcount
    if not renamed:
        raise HTTPException(404, "Song not found")
    old_name = f"{body.from_title} – {body.from_artist}" if body.from_artist else body.from_title
    new_name = f"{title} – {artist}" if artist else title
    audit.record(db, user, "music.rename", f"\"{old_name}\" to \"{new_name}\"", plays=renamed)
    # The new name is right now, so no correction may turn it into something else; earlier
    # corrections to the old name now lead to the new one.
    db.execute(text("DELETE FROM music_corrections WHERE from_title = :t AND from_artist = :a"),
               {"t": new_t, "a": new_a})
    db.execute(
        text(
            "UPDATE music_corrections SET title = :title, artist = :artist"
            " WHERE lower(trim(title)) = :t AND lower(trim(coalesce(artist, ''))) = :a"
        ),
        {"title": title, "artist": artist, "t": old_t, "a": old_a},
    )
    if (old_t, old_a) != (new_t, new_a):
        db.execute(
            text(
                "INSERT INTO music_corrections (from_title, from_artist, title, artist, created_by_name)"
                " VALUES (:t, :a, :title, :artist, :by)"
                " ON CONFLICT (from_title, from_artist) DO UPDATE"
                " SET title = EXCLUDED.title, artist = EXCLUDED.artist,"
                "     created_by_name = EXCLUDED.created_by_name, created_at = now()"
            ),
            {"t": old_t, "a": old_a, "title": title, "artist": artist, "by": user.name},
        )
    return {"renamed": renamed, "title": title, "artist": artist}


# Same kind or not: "Alien" (topic) and "Aliens" (other) are still the same tag.
DUPLICATES_SQL = """
    WITH c AS (
        SELECT t.id, t.name, t.slug, t.kind, count(DISTINCT vt.video_id) AS video_count,
               lower(regexp_replace(t.name, '^(the|a|an) ', '', 'i')) AS bare
        FROM tags t LEFT JOIN video_tags vt ON vt.tag_id = t.id
        GROUP BY t.id
    )
    SELECT json_build_object('id', a.id, 'name', a.name, 'slug', a.slug, 'kind', a.kind,
                             'video_count', a.video_count) AS a,
           json_build_object('id', b.id, 'name', b.name, 'slug', b.slug, 'kind', b.kind,
                             'video_count', b.video_count) AS b,
           round(similarity(a.bare, b.bare)::numeric, 2) AS similarity
    FROM c a JOIN c b ON a.id < b.id
    WHERE ((a.bare % b.bare AND similarity(a.bare, b.bare) >= :min)
           OR regexp_replace(a.bare, '(e?s)$', '') = regexp_replace(b.bare, '(e?s)$', ''))
      AND NOT EXISTS (SELECT 1 FROM tag_distinct d WHERE d.tag_a = a.id AND d.tag_b = b.id)
    ORDER BY (regexp_replace(a.bare, '(e?s)$', '') = regexp_replace(b.bare, '(e?s)$', '')) DESC,
             similarity(a.bare, b.bare) DESC, a.video_count + b.video_count DESC
    LIMIT :limit
"""


@router.get("/tags/duplicates")
def tag_duplicates(
    min_similarity: float = Query(default=0.55, ge=0.3, le=1),
    limit: int = Query(default=200, ge=1, le=500),
    db: Connection = Depends(get_db),
    _: User = Depends(require("admin")),
):
    """Pairs of tags that look like the same thing: similar spelling, singular/plural, or only a
    leading "The" apart. Pairs marked as different are left out."""
    rows = db.execute(text(DUPLICATES_SQL), {"min": min_similarity, "limit": limit}).mappings()
    return [dict(r) for r in rows]


@router.post("/tags/distinct", status_code=204)
def mark_distinct(body: TagPair, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Two look-alike tags are different (e.g. "World War I" and "World War II")."""
    a, b = sorted((body.tag_a, body.tag_b))
    if a == b:
        raise HTTPException(422, "Pick two different tags")
    db.execute(
        text("INSERT INTO tag_distinct (tag_a, tag_b) VALUES (:a, :b) ON CONFLICT DO NOTHING"), {"a": a, "b": b}
    )
    names = dict(db.execute(text("SELECT id, name FROM tags WHERE id IN (:a, :b)"), {"a": a, "b": b}).all())
    audit.record(db, user, "tag.distinct", f"\"{names.get(a, a)}\" and \"{names.get(b, b)}\" are different",
                 tag_a=a, tag_b=b)


@router.get("/audit")
def audit_log(
    limit: int = Query(default=100, ge=1, le=500),
    db: Connection = Depends(get_db),
    _: User = Depends(require("admin")),
):
    """The latest admin actions, newest first."""
    rows = db.execute(
        text("SELECT id, at, actor_name, action, target, details FROM admin_audit ORDER BY at DESC LIMIT :limit"),
        {"limit": limit},
    ).mappings()
    return [dict(r) for r in rows]


@router.get("/refusals")
def gemini_refusals(db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    """Videos with passages Gemini refused to transcribe, read or translate (its recitation check
    on quoted scripture or songs), newest first, with each passage."""
    rows = db.execute(
        text(
            """
            SELECT r.id, r.video_id, v.title, r.step, r.lang, r.start_s, r.end_s, r.outcome, r.detail, r.created_at
            FROM gemini_refusals r JOIN videos v ON v.id = r.video_id
            WHERE v.removed_at IS NULL
            ORDER BY r.video_id, r.step, r.lang, r.start_s NULLS FIRST, r.id
            """
        )
    ).mappings()
    videos: dict = {}
    for r in rows:
        v = videos.setdefault(r["video_id"], {"video_id": r["video_id"], "title": r["title"],
                                              "latest": r["created_at"], "passages": []})
        v["latest"] = max(v["latest"], r["created_at"])
        v["passages"].append({k: r[k] for k in ("id", "step", "lang", "start_s", "end_s", "outcome", "detail")})
    return sorted(videos.values(), key=lambda v: v["latest"], reverse=True)


@router.delete("/refusals/{refusal_id}", status_code=204)
def dismiss_refusal(refusal_id: int, db: Connection = Depends(get_db), user: User = Depends(require("admin"))):
    """Takes a passage off the list (checked, or fixed by hand)."""
    gone = db.execute(
        text("DELETE FROM gemini_refusals r USING videos v WHERE r.id = :id AND v.id = r.video_id"
             " RETURNING r.video_id, r.step, r.outcome, v.title"),
        {"id": refusal_id},
    ).first()
    if not gone:
        raise HTTPException(404, "Not on the list")
    audit.record(db, user, "refusal.dismiss", f"\"{gone.title}\"", video_id=gone.video_id,
                 step=gone.step, outcome=gone.outcome)


@router.get("/searches")
def searches(limit: int = Query(default=200, ge=1, le=1000), db: Connection = Depends(get_db),
             _: User = Depends(require("admin"))):
    """What members searched for: the latest searches (with how much each found) and the most
    searched words of the last 30 days."""
    recent = db.execute(
        text("SELECT id, at, user_name, query, videos, moments FROM search_log ORDER BY at DESC LIMIT :limit"),
        {"limit": limit},
    ).mappings()
    top = db.execute(
        text(
            """
            SELECT lower(query) AS query, count(*) AS times, count(DISTINCT user_sub) AS members,
                   bool_or(videos + moments > 0) AS found
            FROM search_log WHERE at > now() - interval '30 days'
            GROUP BY 1 ORDER BY times DESC, max(at) DESC LIMIT 20
            """
        )
    ).mappings()
    return {"recent": [dict(r) for r in recent], "top": [dict(r) for r in top]}


@router.get("/watching")
def watching(limit: int = Query(default=200, ge=1, le=1000), member: str | None = Query(default=None, max_length=200),
             db: Connection = Depends(get_db), _: User = Depends(require("admin"))):
    """Watch history: which member watched which video, latest first, how far, and with which
    translation; optionally of one member. Also the members, for the filter."""
    rows = db.execute(
        text(
            """
            SELECT w.user_sub, coalesce(w.user_name, w.user_sub) AS user_name, w.video_id, v.title,
                   w.position_s, w.duration_s, w.watched, w.lang, w.dubbed, w.started_at, w.updated_at
            FROM watch_progress w JOIN videos v ON v.id = w.video_id
            WHERE CAST(:member AS text) IS NULL OR w.user_sub = CAST(:member AS text)
            ORDER BY w.updated_at DESC LIMIT :limit
            """
        ),
        {"member": member, "limit": limit},
    ).mappings()
    members = db.execute(
        text(
            """
            SELECT user_sub, coalesce(max(user_name), user_sub) AS user_name, count(*) AS videos,
                   max(updated_at) AS last_at
            FROM watch_progress GROUP BY user_sub ORDER BY last_at DESC
            """
        )
    ).mappings()
    return {"recent": [dict(r) for r in rows], "members": [dict(m) for m in members]}


@router.patch("/videos/{video_id}/segments/{segment_id}")
def edit_segment(video_id: UUID, segment_id: int, body: SegmentEdit, db: Connection = Depends(get_db),
                 user: User = Depends(require("admin"))):
    """Corrects one line of the original transcript (and its English translation, for a line not
    spoken in English). Saved translations into other languages keep their own line."""
    old = db.execute(
        text("SELECT s.text, s.translation, v.title FROM transcript_segments s JOIN videos v ON v.id = s.video_id"
             " WHERE s.id = :sid AND s.video_id = :id FOR UPDATE OF s"),
        {"sid": segment_id, "id": video_id},
    ).first()
    if not old:
        raise HTTPException(404, "The transcript has no such line")
    new_text = " ".join(body.text.split())
    new_tr = " ".join(body.translation.split()) if body.translation is not None else old.translation
    new_tr = new_tr or None
    if (new_text, new_tr) != (old.text, old.translation):
        db.execute(text("UPDATE transcript_segments SET text = :t, translation = :tr WHERE id = :sid"),
                   {"t": new_text, "tr": new_tr, "sid": segment_id})
        audit.record(db, user, "transcript.edit", f"\"{old.title}\"", video_id=video_id, segment=segment_id,
                     old=old.text, new=new_text, old_translation=old.translation, new_translation=new_tr)
    return {"id": segment_id, "text": new_text, "translation": new_tr}


@router.patch("/videos/{video_id}/summary")
def edit_summary(video_id: UUID, body: SummaryEdit, db: Connection = Depends(get_db),
                 user: User = Depends(require("admin"))):
    """Corrects the summary (the description under the title). It is kept when the summary is
    made again; empty gives the next analysis the summary back."""
    old = db.execute(text("SELECT summary, title FROM videos WHERE id = :id AND removed_at IS NULL FOR UPDATE"),
                     {"id": video_id}).first()
    if not old:
        raise HTTPException(404, "Video not found")
    summary = body.summary.strip() or None
    if summary != old.summary:
        db.execute(text("UPDATE videos SET summary = CAST(:s AS text), summary_edited = (CAST(:s AS text) IS NOT NULL), updated_at = now()"
                        " WHERE id = :id"), {"s": summary, "id": video_id})
        audit.record(db, user, "summary.edit", f"\"{old.title}\"", video_id=video_id, old=old.summary, new=summary)
    return {"summary": summary}
