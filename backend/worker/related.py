"""Search words for topics, so a search finds a topic by another word than its name: "spaceships"
finds UFO, "freemasonry" finds Freemasons. Gemini writes up to 10 per topic, in batches; a few
cents for the whole library, afterwards only new topics (with the map lookup, every half hour).

    docker compose exec api python -m app.cli related-words [--again]
"""

import logging
import re

from sqlalchemy import text

from app.db import engine
from worker import gemini

log = logging.getLogger("worker.related")

BATCH = 150
MAX_WORDS = 10

PROMPT = """Below are topics of a video library (history, religion, esoterica, aliens, current
events), one per line as "id: name (kind)". For each topic, give up to 10 words or short phrases
someone might type into a search box when they are looking for videos on it, including people
who don't know the right term:
- synonyms, other names, translations in common use, spellings and abbreviations, both ways
  ("UFO" <-> "unidentified flying object");
- the plain everyday words for it, even when less precise: "UFO" -> flying saucer, spaceship,
  alien spacecraft, UAP; "Freemasons" -> masons, masonic lodge; "Anunnaki" -> sumerian gods;
- the people, things or acts it is mainly about ("Exorcism" -> demon possession, casting out demons).
Lowercase unless a proper name. Leave out the name itself and words that would mostly find
something else (no broad categories: not "Egypt" for "Great Pyramid of Giza"). For a person:
other names, titles and spellings only. Return every id."""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "topics": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"id": {"type": "INTEGER"}, "words": {"type": "ARRAY", "items": {"type": "STRING"}}},
                "required": ["id", "words"],
            },
        }
    },
    "required": ["topics"],
}


def clean_words(name: str, words) -> str | None:
    """"flying saucer, spaceship": without the name itself, repeats, or overlong phrases."""
    out: dict[str, str] = {}
    for w in words if isinstance(words, list) else []:
        w = re.sub(r"\s+", " ", str(w)).strip(" .,;\"'")
        if 2 <= len(w) <= 40 and w.lower() != name.lower() and w.lower() not in out:
            out[w.lower()] = w
    return ", ".join(list(out.values())[:MAX_WORDS]) or None


def relate_tags(again: bool = False) -> dict:
    """Writes the search words of topics that some video has and that have none yet (with
    again: all). Returns counts and the Gemini usage."""
    with engine.connect() as db:
        rows = db.execute(text(
            "SELECT t.id, t.name, t.kind FROM tags t"
            " WHERE EXISTS (SELECT 1 FROM video_tags vt WHERE vt.tag_id = t.id)"
            + ("" if again else " AND t.related_at IS NULL") + " ORDER BY t.id"
        )).all()
    usage = gemini.Usage()
    done = 0
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        listing = "\n".join(f"{r.id}: {r.name} ({r.kind})" for r in batch)
        result = gemini.generate_json([PROMPT, listing], SCHEMA, usage, "related")
        answers = {a["id"]: a.get("words") for a in result.get("topics", []) if isinstance(a.get("id"), int)}
        with engine.begin() as db:
            for r in batch:
                if r.id in answers:
                    db.execute(text("UPDATE tags SET related = :w, related_at = now() WHERE id = :id"),
                               {"w": clean_words(r.name, answers[r.id]), "id": r.id})
                    done += 1
    if rows:
        log.info("related words: %d topics [%s]", done, usage)
    return {"topics": len(rows), "done": done, "usage": str(usage)}
