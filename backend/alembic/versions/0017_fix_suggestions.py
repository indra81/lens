"""Suggest a fix: members point out a mistake on a video page (a wrong name or word in the
transcript, a missing or wrong translation, text on screen, the title or description). The admin
gets an email and sees the open suggestions on the processing page; the check mark deletes one.

One open suggestion per member, video, part and language: suggesting again updates it.

Revision ID: 0017
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE fix_suggestions (
            id            bigserial PRIMARY KEY,
            video_id      uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            part          text NOT NULL CHECK (part IN ('transcript', 'translation', 'screen', 'description', 'other')),
            lang          text NOT NULL DEFAULT '',   -- the translation shown, '' = the original
            t_s           real,                       -- where the player was
            note          text NOT NULL DEFAULT '',
            reporter_sub  text NOT NULL,
            reporter_name text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (video_id, part, lang, reporter_sub)
        );
        CREATE INDEX fix_suggestions_by ON fix_suggestions (reporter_sub, created_at);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE fix_suggestions")
