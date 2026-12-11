"""Translating a video's text with Gemini, on request, saved for everyone after.

What is translated: the title, the summary, every transcript line (from the words as
spoken, so nothing is lost going through English), the events in "Dates mentioned", the key
visuals (name and description), the text on screen, the video's tags and the headings of those sections.

The work runs in the api process after the request returns (FastAPI background task);
the page polls until it is done. Long transcripts go in parts, so the page can show progress.
"""

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import bindparam

from app import refusals
from app.config import settings
from app.db import engine
from worker import gemini  # the worker's Gemini client; same image

log = logging.getLogger("app.translate")

# Languages listed on the video page (ISO code: name as given to Gemini). Members can also
# type any other language; those get the code x-<name> and appear in the list once used.
LANGUAGES = {
    "af": "Afrikaans", "ar": "Arabic", "bn": "Bengali", "bg": "Bulgarian",
    "zh": "Chinese (simplified)", "zh-tw": "Chinese (traditional)", "hr": "Croatian", "cs": "Czech",
    "da": "Danish", "nl": "Dutch", "en": "English", "fi": "Finnish", "fr": "French", "de": "German",
    "el": "Greek", "he": "Hebrew", "hi": "Hindi", "hu": "Hungarian", "id": "Indonesian",
    "it": "Italian", "ja": "Japanese", "ko": "Korean", "ms": "Malay", "no": "Norwegian",
    "fa": "Persian", "pl": "Polish", "pt": "Portuguese", "ro": "Romanian", "ru": "Russian",
    "sr": "Serbian", "es": "Spanish", "sw": "Swahili", "sv": "Swedish", "tl": "Tagalog",
    "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "vi": "Vietnamese",
}
NAME_MAX = 40

# Headings on the video page that belong to the translated content (key: English).
LABELS = {
    "key_visuals": "Key visuals", "dates": "Dates mentioned", "ocr": "Text on screen",
    "transcript": "Transcript", "landmark": "Landmarks", "statue": "Statues", "place": "Places",
    "artifact": "Artifacts", "artwork": "Artworks", "map": "Maps", "event": "Historical events",
    "symbol": "Symbols & hidden motifs",
}


def resolve(name: str) -> tuple[str, str]:
    """A language typed by a member -> (code, name). Listed languages keep their ISO code."""
    name = " ".join(name.split())
    if not 2 <= len(name) <= NAME_MAX or not all(c.isalpha() or c in " ()'-" for c in name):
        raise ValueError("Type a language name: letters only, at most 40 characters")
    for code, known in LANGUAGES.items():
        if name.lower() in (known.lower(), known.split(" (")[0].lower(), code):
            return code, known
    name = name[0].upper() + name[1:]
    slug = "-".join("".join(c for c in name.lower() if c.isalpha() or c == " ").split())
    if not slug:
        raise ValueError("Type a language name")
    return f"x-{slug}", name


PART_CHARS = 6000   # characters of source text per Gemini call
PART_ITEMS = 150    # and at most this many lines
STALE_AFTER = timedelta(minutes=20)  # a "working" row this old was cut off (api restart); may start again

SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "string"}}},
          "required": ["items"]}


def system_prompt(lang_name: str) -> str:
    return (
        f"Translate each string of the JSON array into {lang_name}. The strings all belong to one video "
        "(title, summary, transcript lines, notes, text shown on screen, tags, page headings), so keep the meaning "
        "in context. Return exactly one translated string per input string, in the same order, keeping line breaks. "
        "Keep names of people, places and books recognisable; keep numbers and dates as they are. "
        "Do not add, explain or leave out anything. An item already in the target language stays as it is."
    )


def is_stale(status: str, updated_at: datetime) -> bool:
    return status == "working" and datetime.now(timezone.utc) - updated_at > STALE_AFTER


def split_parts(items: list[str]) -> list[list[int]]:
    """Groups item indexes into parts of at most PART_CHARS characters / PART_ITEMS items."""
    parts: list[list[int]] = []
    size = 0
    for i, item in enumerate(items):
        if not parts or size + len(item) > PART_CHARS or len(parts[-1]) >= PART_ITEMS:
            parts.append([])
            size = 0
        parts[-1].append(i)
        size += len(item)
    return parts


def _translate_part(items: list[str], lang_name: str, usage: gemini.Usage,
                    refused: set[str] | None = None) -> list[str]:
    listing = json.dumps(items, ensure_ascii=False)
    for _attempt in range(2):
        try:
            out = gemini.generate_json([listing], SCHEMA, usage, "translate", system=system_prompt(lang_name),
                                       max_output_tokens=32768, model=settings.gemini_translate_model)["items"]
        except gemini.GeminiRefused as exc:  # recitation: a quoted Bible verse or song in the target language
            log.warning("translation of %d items declined: %s", len(items), exc)
            break
        if len(out) == len(items):
            return [o.strip() for o in out]
        log.warning("translation gave %d items for %d, asking again", len(out), len(items))
    if len(items) > 1:  # still off: halve the part, so one line can't spoil a hundred
        mid = len(items) // 2
        return (_translate_part(items[:mid], lang_name, usage, refused)
                + _translate_part(items[mid:], lang_name, usage, refused))
    if refused is not None and items:
        refused.add(items[0])
    return items  # one line Gemini won't translate: keep the original


def _words(t: str) -> list[str]:
    return re.findall(r"\w+", t.lower())


def looks_kept(source: str, out: str) -> bool:
    """True when a translated line came back (nearly) as it went in: at least 80% of its words
    unchanged. (Lower catches real translations that keep names, numbers and loanwords.)"""
    a, b = _words(source), set(_words(out))
    return bool(a) and sum(w in b for w in a) / len(a) >= 0.8


def _kept_prompt(lang_name: str) -> str:
    return (
        f"Each string of the JSON array is a line quoted in another language (for example Italian, Spanish or "
        f"Latin) in a video. Translate every string into {lang_name}; none may stay in its original language. "
        "Return exactly one translated string per input string, in the same order. Keep names of people and places."
    )


def redo_kept(lines: list[tuple[str, str | None, str | None]], outs: list[str], lang: str, lang_name: str,
              usage: gemini.Usage, refused: set[str]) -> list[str]:
    """Second pass for transcript lines spoken in another language that Gemini handed back
    untranslated (it tends to keep quotations as they are). lines: (text, language, English
    translation). Asks again plainly; a line still kept is translated from its English version;
    one with no way through stays as it was and (3 words or more) is added to refused, so it is
    listed on the admin page."""
    outs = list(outs)
    todo = [i for i, ((src, language, _), out) in enumerate(zip(lines, outs))
            if language and language != lang and src.strip() and looks_kept(src, out)]
    if not todo:
        return outs
    try:
        again = gemini.generate_json([json.dumps([lines[i][0] for i in todo], ensure_ascii=False)], SCHEMA, usage,
                                     "translate", system=_kept_prompt(lang_name), max_output_tokens=8192,
                                     model=settings.gemini_translate_model)["items"]
    except gemini.GeminiRefused:
        again = []
    if len(again) == len(todo):
        for i, t in zip(todo, again):
            if not looks_kept(lines[i][0], t):
                outs[i] = t.strip()
    still = [i for i in todo if looks_kept(lines[i][0], outs[i])]
    via_english = [i for i in still if lines[i][2]]
    if lang == "en":
        for i in via_english:
            outs[i] = lines[i][2]
    elif via_english:
        for i, t in zip(via_english, _translate_part([lines[i][2] for i in via_english], lang_name, usage)):
            outs[i] = t
    left = [i for i in still if looks_kept(lines[i][0], outs[i])]
    for i in left:  # keeps the first answer; a line of a few words is mostly names ("Adolf Hitler.")
        if len(_words(lines[i][0])) >= 3:
            refused.add(lines[i][0])
    log.info("%d lines came back untranslated; %d translated on a second try", len(todo), len(todo) - len(left))
    return outs


def _untranslated(entries: list[tuple[str, str, str]], out: list[str], refused: set[str], src: dict) -> list[dict]:
    """The lines Gemini refused to translate (kept in the original), with where they are in the video."""
    when = {("segments", str(k)): s.start_s for k, s in enumerate(src["segments"])}
    when |= {("ocr", str(f.id)): f.t_s for f in src["frames"]}
    return [refusals.refusal(when.get((group, key)), when.get((group, key)), "original", f"{group}: {original}")
            for (group, key, original), t in zip(entries, out) if original in refused and t == original]


def _source(db, video_id: str) -> dict:
    v = db.execute(text("SELECT title, summary FROM videos WHERE id = :id"), {"id": video_id}).one()
    segs = db.execute(text("SELECT text, language, translation, start_s FROM transcript_segments WHERE video_id = :id ORDER BY start_s, id"),
                      {"id": video_id}).all()
    dates = db.execute(text("SELECT id, event FROM video_dates WHERE video_id = :id ORDER BY id"),
                       {"id": video_id}).all()
    frames = db.execute(text("SELECT id, t_s, subject, description, has_text, ocr_text FROM frames WHERE video_id = :id"
                             " AND (subject IS NOT NULL OR (has_text AND ocr_text <> '')) ORDER BY t_s"),
                        {"id": video_id}).all()
    tags = db.execute(text("SELECT t.id, t.name FROM video_tags vt JOIN tags t ON t.id = vt.tag_id"
                           " WHERE vt.video_id = :id ORDER BY t.name"), {"id": video_id}).all()
    return {"title": v.title or "", "summary": v.summary or "", "segments": segs, "dates": dates, "frames": frames,
            "tags": tags}


def _entries(src: dict) -> list[tuple[str, str, str]]:
    """Everything translated, as one flat list of (group, key, text); the result is put back by group."""
    entries: list[tuple[str, str, str]] = [("title", "", src["title"]), ("summary", "", src["summary"])]
    entries += [("segments", str(k), s.text or "") for k, s in enumerate(src["segments"])]
    entries += [("dates", str(d.id), d.event or "") for d in src["dates"]]
    for f in src["frames"]:
        if f.subject:
            entries += [("visuals", str(f.id), f.subject), ("visual_notes", str(f.id), f.description or "")]
        if f.has_text and f.ocr_text:
            entries.append(("ocr", str(f.id), f.ocr_text))
    entries += [("tags", str(t.id), t.name) for t in src["tags"]]
    entries += [("labels", k, v) for k, v in LABELS.items()]
    return entries


def memory_key(t: str) -> str:
    """A line as remembered: case, spacing and punctuation don't count ("His name is..." and
    "his name is" are the same line), since a new transcript often differs in just that."""
    return " ".join(_words(t))


def memory_from(entries: list[tuple[str, str, str]], content: dict) -> dict[str, str]:
    """Source text -> its saved translation (corrections included), from a finished translation.
    Lines left untranslated (refused) are not remembered, so they are asked again."""
    memory: dict[str, str] = {}
    segments = content.get("segments") or []
    for group, key, source in entries:
        if group in ("title", "summary"):
            out = content.get(group)
        elif group == "segments":
            out = segments[int(key)] if int(key) < len(segments) else None
        else:
            out = (content.get(group) or {}).get(key)
        if source.strip() and isinstance(out, str) and out.strip() and out != source:
            memory.setdefault(memory_key(source), out)
    return memory


def saved_translations(db, video_id: str) -> list[dict]:
    """Before a reprocess replaces the transcript: each finished translation of the video, with
    what it said for each line (memory_from), so the new one can reuse every unchanged line."""
    rows = db.execute(text("SELECT lang, lang_name, requested_by, content FROM video_translations"
                           " WHERE video_id = :id AND status = 'done' AND content IS NOT NULL"), {"id": video_id}).all()
    if not rows:
        return []
    entries = _entries(_source(db, video_id))
    return [{"lang": r.lang, "lang_name": r.lang_name, "requested_by": r.requested_by,
             "memory": memory_from(entries, r.content)} for r in rows]


def run(video_id: str, lang: str, memory: dict[str, str] | None = None) -> None:
    """Background task: translates the video and stores the result. Never raises. With memory
    (after a reprocess, see saved_translations) lines translated before are reused as they were
    and only new or changed text goes to Gemini."""
    usage = gemini.Usage()
    memory = memory or {}
    try:
        with engine.connect() as db:
            src = _source(db, video_id)
            lang_name = db.execute(text("SELECT lang_name FROM video_translations WHERE video_id = :id AND lang = :lang"),
                                   {"id": video_id, "lang": lang}).scalar_one()
        entries = _entries(src)
        items = [e[2] for e in entries]
        out = list(items)
        spoken_in_target = {str(k) for k, s in enumerate(src["segments"]) if s.language == lang}
        todo = [i for i, (group, key, t) in enumerate(entries)
                if t.strip() and not (group == "segments" and key in spoken_in_target)]
        reused = {i for i in todo if memory_key(items[i]) in memory}
        for i in reused:
            out[i] = memory[memory_key(items[i])]
        todo = [i for i in todo if i not in reused]
        if memory:
            log.info("translation of %s into %s: %d lines reused, %d to translate", video_id, lang, len(reused), len(todo))
        parts = split_parts([items[i] for i in todo])
        _progress(video_id, lang, 0, len(parts))
        refused: set[str] = set()
        for n, part in enumerate(parts, 1):
            idx = [todo[k] for k in part]
            for i, t in zip(idx, _translate_part([items[i] for i in idx], lang_name, usage, refused)):
                out[i] = t
            _progress(video_id, lang, n, len(parts))
        seg_at = [i for i, e in enumerate(entries) if e[0] == "segments" and i not in reused]
        fixed = redo_kept([(src["segments"][int(entries[i][1])].text or "", src["segments"][int(entries[i][1])].language,
                            src["segments"][int(entries[i][1])].translation) for i in seg_at],
                          [out[i] for i in seg_at], lang, lang_name, usage, refused)
        for i, t in zip(seg_at, fixed):
            out[i] = t
        content: dict = {"title": out[0], "summary": out[1], "segments": [],
                         "dates": {}, "visuals": {}, "visual_notes": {}, "ocr": {}, "tags": {}, "labels": {}}
        for (group, key, _), t in zip(entries[2:], out[2:]):
            if group == "segments":
                content["segments"].append(t)
            else:
                content[group][key] = t
        with engine.begin() as db:
            db.execute(
                text("UPDATE video_translations SET status = 'done', content = :c, error = NULL, cost_usd = :cost,"
                     " updated_at = now() WHERE video_id = :id AND lang = :lang")
                .bindparams(bindparam("c", type_=JSONB)),
                {"c": content, "cost": usage.cost_usd, "id": video_id, "lang": lang},
            )
        refusals.replace(video_id, "translation", _untranslated(entries, out, refused, src), lang)
        log.info("translated %s into %s: %s", video_id, lang, usage)
    except Exception as exc:  # noqa: BLE001
        log.exception("translating %s into %s failed", video_id, lang)
        message = ("Translation is not available right now (Gemini credits used up). Try again later."
                   if isinstance(exc, gemini.GeminiOutOfCredits) else f"Translation failed: {exc}")
        with engine.begin() as db:
            db.execute(text("UPDATE video_translations SET status = 'failed', error = :e, cost_usd = :cost,"
                            " updated_at = now() WHERE video_id = :id AND lang = :lang"),
                       {"e": message[:500], "cost": usage.cost_usd, "id": video_id, "lang": lang})


def translate_new_lines(video_id: str, seg_rows: list[dict], frame_rows: list[dict],
                        usage: gemini.Usage) -> dict[str, dict]:
    """For a refresh (worker merge_new): the new transcript lines and slides translated into every
    language the video already has, before they are stored. A line already in that language is
    kept as it is. Per language: {"segments": [...], "ocr": [...], "refused": [refusal...]}."""
    if not seg_rows and not frame_rows:
        return {}
    with engine.connect() as db:
        langs = db.execute(text("SELECT lang, lang_name FROM video_translations WHERE video_id = :id"
                                " AND status = 'done'"), {"id": video_id}).all()
    out: dict[str, dict] = {}
    for lang, lang_name in langs:
        todo = [i for i, r in enumerate(seg_rows) if r["text"].strip() and r.get("language") != lang]
        texts = [seg_rows[i]["text"] for i in todo] + [f["ocr"] for f in frame_rows]
        done = list(texts)
        refused: set[str] = set()
        for part in split_parts(texts):
            for k, t in zip(part, _translate_part([texts[k] for k in part], lang_name, usage, refused)):
                done[k] = t
        segments = [r["text"] for r in seg_rows]
        for j, i in enumerate(todo):
            segments[i] = done[j]
        segments = redo_kept([(r["text"], r.get("language"), r.get("translation")) for r in seg_rows],
                             segments, lang, lang_name, usage, refused)
        untranslated = [refusals.refusal(r["start"], r["start"], "original", f"segments: {r['text']}")
                        for r, t in zip(seg_rows, segments) if r["text"] in refused and t == r["text"]]
        untranslated += [refusals.refusal(f["t"], f["t"], "original", f"ocr: {f['ocr']}")
                         for f, t in zip(frame_rows, done[len(todo):]) if f["ocr"] in refused and t == f["ocr"]]
        out[lang] = {"segments": segments, "ocr": done[len(todo):], "refused": untranslated}
    return out


def apply_new_lines(db, video_id: str, translated: dict[str, dict], old_ids: list[int], new_ids: list[int],
                    order: list[int], frame_ids: list[int]) -> list[str]:
    """Puts the translated new lines into each saved translation, in the transcript's new order,
    keeping every old line (and any correction) as it is. Inside the transaction that stores the
    new lines. Returns the languages updated."""
    changed = []
    for lang, t in translated.items():
        row = db.execute(text("SELECT content FROM video_translations WHERE video_id = :id AND lang = :lang"
                              " AND status = 'done' FOR UPDATE"), {"id": video_id, "lang": lang}).first()
        if not row:
            continue
        content = row.content
        old = content.get("segments", [])
        if len(old) != len(old_ids):
            log.warning("translation %s of %s doesn't match the transcript; new lines left out", lang, video_id)
            continue
        by_id = dict(zip(old_ids, old)) | dict(zip(new_ids, t["segments"]))
        content["segments"] = [by_id[i] for i in order]
        content.setdefault("ocr", {}).update({str(f): o for f, o in zip(frame_ids, t["ocr"])})
        db.execute(text("UPDATE video_translations SET content = :c, updated_at = now()"
                        " WHERE video_id = :id AND lang = :lang").bindparams(bindparam("c", type_=JSONB)),
                   {"c": content, "id": video_id, "lang": lang})
        changed.append(lang)
    return changed


def _progress(video_id: str, lang: str, done: int, total: int) -> None:
    with engine.begin() as db:
        db.execute(text("UPDATE video_translations SET parts_done = :d, parts_total = :t, updated_at = now()"
                        " WHERE video_id = :id AND lang = :lang"),
                   {"d": done, "t": total, "id": video_id, "lang": lang})
