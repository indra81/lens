import logging

from fastapi import FastAPI
from sqlalchemy import text

from app.config import settings
from app.db import engine
from app.routers import (admin, community, connections, dubs, fixes, ingest, media, music, places, progress,
                         search, series, timeline, translations, videos)

# The app's own log lines (rejected tokens, video playback, admin actions) at INFO level; libraries
# stay at WARNING (httpx would log every Drive request URL, which can carry the API key).
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("app").setLevel(logging.INFO)

# Signed video and screenshot links are only as safe as this secret: never run the public site
# with the built-in development value.
if settings.public_base_url.startswith("https://") and settings.url_signing_secret in ("", "dev-only-change-me"):
    raise RuntimeError("URL_SIGNING_SECRET is not set: refusing to start (signed links would be forgeable)")

app = FastAPI(
    title=f"{settings.app_name} API",
    docs_url="/api/docs" if settings.api_docs else None,
    openapi_url="/api/openapi.json" if settings.api_docs else None,
    redoc_url=None,
)

for r in (ingest.router, videos.router, media.router, community.router, search.router, series.router, admin.router,
          connections.router, music.router, timeline.router, translations.router, dubs.router,
          fixes.router, progress.router, places.router):
    app.include_router(r)


@app.get("/api/health", tags=["health"])
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"ok": True}
