from fastapi import FastAPI
from sqlalchemy import text

from app.config import settings
from app.db import engine
from app.routers import admin, community, connections, ingest, media, music, search, series, timeline, translations, videos

app = FastAPI(
    title=f"{settings.app_name} API",
    docs_url="/api/docs" if settings.api_docs else None,
    openapi_url="/api/openapi.json" if settings.api_docs else None,
    redoc_url=None,
)

for r in (ingest.router, videos.router, media.router, community.router, search.router, series.router, admin.router,
          connections.router, music.router, timeline.router, translations.router):
    app.include_router(r)


@app.get("/api/health", tags=["health"])
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"ok": True}
