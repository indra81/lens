"""Coordinates for place and landmark topics (the Map page). Gemini looks up the names in
batches, with a few video titles per place so "Georgia" or "Alexandria" lands in the right
country. A few tenths of a cent for the whole library; afterwards only new places are looked up.

    docker compose exec api python -m app.cli geocode [--again]
"""

import logging

from sqlalchemy import text

from app.db import engine
from worker import gemini

log = logging.getLogger("worker.geocode")

GEO_KINDS = ("place", "landmark")
BATCH = 60

PROMPT = """Below are places and landmarks named in videos of a video library, one per line as
"id: name (kind; titles of videos that mention it)". For each, give where it is on Earth:
latitude and longitude in decimal degrees, and the precision:
  country  a country, empire or kingdom as a whole: its geographic centre
  region   a state, province, region, sea, mountain range, river or desert: its centre
  city     a city, town or village: its centre
  site     a building, monument, ruin, temple, bridge or other exact spot
Use the video titles only to tell apart places with the same name. A historic place (Babylon,
Troy, the Roman Empire) goes where it was. Set on_earth false for what isn't on Earth or has no
real location: planets, moons and stars (Jupiter, Mars, Sirius), mythical or fictional places
(Atlantis, Hyperborea, Eden), and vague ones ("the West", "the Middle East" is fine as a region).
Return every id."""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "places": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "INTEGER"},
                    "on_earth": {"type": "BOOLEAN"},
                    "lat": {"type": "NUMBER"},
                    "lon": {"type": "NUMBER"},
                    "precision": {"type": "STRING", "enum": ["country", "region", "city", "site"]},
                },
                "required": ["id", "on_earth"],
            },
        }
    },
    "required": ["places"],
}


def valid_location(answer: dict) -> tuple[float, float, str | None] | None:
    """(lat, lon, precision) when the answer is a usable point on Earth, else None."""
    if not answer.get("on_earth"):
        return None
    try:
        lat, lon = float(answer["lat"]), float(answer["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    precision = answer.get("precision")
    return lat, lon, precision if precision in ("country", "region", "city", "site") else None


def _pending(again: bool) -> list[dict]:
    """Place and landmark topics that some video has and that weren't looked up yet (with
    again: all of them), except those an admin placed by hand."""
    with engine.connect() as db:
        return [dict(r) for r in db.execute(
            text(
                f"""
                SELECT t.id, t.name, t.kind,
                       (SELECT string_agg(x.title, ' | ') FROM (
                           SELECT v.title FROM video_tags vt JOIN videos v ON v.id = vt.video_id
                           WHERE vt.tag_id = t.id ORDER BY v.created_at LIMIT 3) x) AS titles
                FROM tags t
                WHERE t.kind IN ('place', 'landmark')
                  AND t.geo_source IS DISTINCT FROM 'manual'
                  {"" if again else "AND t.geo_checked_at IS NULL"}
                  AND EXISTS (SELECT 1 FROM video_tags vt WHERE vt.tag_id = t.id)
                ORDER BY t.id
                """
            )
        ).mappings()]


def geocode(again: bool = False) -> dict:
    """Looks up the pending places. Returns counts and the Gemini usage."""
    rows = _pending(again)
    usage = gemini.Usage()
    placed = off_map = 0
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        listing = "\n".join(f"{r['id']}: {r['name']} ({r['kind']}; {r['titles'] or ''})" for r in batch)
        result = gemini.generate_json([PROMPT, listing], SCHEMA, usage, "geocode")
        answers = {a["id"]: a for a in result.get("places", []) if isinstance(a.get("id"), int)}
        with engine.begin() as db:
            for r in batch:
                if (answer := answers.get(r["id"])) is None:
                    continue  # left out of the answer: asked again next time
                loc = valid_location(answer)
                db.execute(
                    text(
                        "UPDATE tags SET lat = :lat, lon = :lon, geo_precision = :p, geo_source = 'ai',"
                        " geo_checked_at = now() WHERE id = :id AND geo_source IS DISTINCT FROM 'manual'"
                    ),
                    {"id": r["id"], "lat": loc and loc[0], "lon": loc and loc[1], "p": loc and loc[2]},
                )
                placed, off_map = (placed + 1, off_map) if loc else (placed, off_map + 1)
    if rows:
        log.info("geocode: %d placed, %d not on the map [%s]", placed, off_map, usage)
    return {"looked_up": len(rows), "placed": placed, "not_on_map": off_map, "usage": str(usage)}
