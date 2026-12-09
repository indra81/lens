"""Members report a translation that is missing or wrong (the Translate menu on a video page).
The admin gets an email and sees the open reports on the processing page; "Done" deletes one.

One open report per member, video and language: reporting again updates it.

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
        CREATE TABLE translation_reports (
            id            bigserial PRIMARY KEY,
            video_id      uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            lang          text NOT NULL DEFAULT '',   -- the translation shown, '' = the original
            t_s           real,                       -- where the player was
            note          text NOT NULL DEFAULT '',
            reporter_sub  text NOT NULL,
            reporter_name text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (video_id, lang, reporter_sub)
        );
        CREATE INDEX translation_reports_by ON translation_reports (reporter_sub, created_at);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE translation_reports")
