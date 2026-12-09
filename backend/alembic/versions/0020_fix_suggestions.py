"""Suggest a fix replaces Report translation: members point out a mistake on a video page (a
wrong name or word in the transcript, a missing or wrong translation, text on screen, the title or
description). The admin gets an email and sees the open suggestions on the processing page; the
check mark deletes one. One open suggestion per member, video, part and language.

Reports already sent (translation_reports, migration 0017) move over as part 'translation'.

Revision ID: 0020
"""

from alembic import op

revision = "0020"
down_revision = "0019"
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

        INSERT INTO fix_suggestions (video_id, part, lang, t_s, note, reporter_sub, reporter_name, created_at)
        SELECT video_id, CASE WHEN lang = '' THEN 'transcript' ELSE 'translation' END, lang, t_s, note,
               reporter_sub, reporter_name, created_at
        FROM translation_reports;

        DROP TABLE translation_reports;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE TABLE translation_reports (
            id            bigserial PRIMARY KEY,
            video_id      uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            lang          text NOT NULL DEFAULT '',
            t_s           real,
            note          text NOT NULL DEFAULT '',
            reporter_sub  text NOT NULL,
            reporter_name text NOT NULL,
            created_at    timestamptz NOT NULL DEFAULT now(),
            UNIQUE (video_id, lang, reporter_sub)
        );
        CREATE INDEX translation_reports_by ON translation_reports (reporter_sub, created_at);
        DROP TABLE fix_suggestions;
        """
    )
