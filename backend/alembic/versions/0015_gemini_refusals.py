"""Passages Gemini refused to transcribe, read or translate (its recitation check on quoted
scripture or songs), so an admin can see which videos have gaps or untranslated lines.

Each analysis step replaces its own rows for the video when it runs again; a translation
replaces the rows of its language.

Revision ID: 0015
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE gemini_refusals (
            id         bigserial PRIMARY KEY,
            video_id   uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            step       text NOT NULL CHECK (step IN ('transcript', 'frames', 'summary', 'translation')),
            lang       text NOT NULL DEFAULT '',   -- the translation's language, else ''
            start_s    real,
            end_s      real,
            outcome    text NOT NULL,              -- paraphrased, missing, tesseract, original
            detail     text,                       -- the line kept untranslated, the text Tesseract read
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX gemini_refusals_video ON gemini_refusals (video_id, step, lang);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE gemini_refusals")
