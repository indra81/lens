"""Saved translations of a video's text, made with Gemini when a member asks for one.

Revision ID: 0012
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE video_translations (
            video_id     uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            lang         text NOT NULL,            -- ISO code from app.translate.LANGUAGES, or x-<name> for others
            lang_name    text NOT NULL,            -- the language as named to Gemini, e.g. "Tagalog"
            status       text NOT NULL DEFAULT 'working' CHECK (status IN ('working', 'done', 'failed')),
            content      jsonb,                    -- title, summary, segments, dates, visuals
            parts_done   int NOT NULL DEFAULT 0,
            parts_total  int NOT NULL DEFAULT 0,
            error        text,
            cost_usd     numeric(10, 5),
            requested_by text,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (video_id, lang)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE video_translations")
