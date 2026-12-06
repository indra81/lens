"""Sung lines in the transcript, and dubbed audio tracks.

transcript_segments.sung: the line is sung (song lyrics), not spoken. Subtitles mark it, dubbing
leaves it out (the original song plays instead).

video_dubs: a translated voice track per video and language, made on request by the worker with
a local text-to-speech voice and saved under the media folder, so it is made only once.
It is also the dubbing queue: status queued -> working -> done / failed.

Revision ID: 0014
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE transcript_segments ADD COLUMN sung boolean NOT NULL DEFAULT false;

        CREATE TABLE video_dubs (
            video_id     uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            lang         text NOT NULL,
            status       text NOT NULL DEFAULT 'queued'
                         CHECK (status IN ('queued', 'working', 'done', 'failed')),
            voice        text,
            path         text,                 -- under the media folder: <video id>/dub-<lang>.m4a
            parts_done   integer NOT NULL DEFAULT 0,
            parts_total  integer NOT NULL DEFAULT 0,
            error        text,
            requested_by text,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (video_id, lang)
        );
        CREATE INDEX video_dubs_queue ON video_dubs (created_at) WHERE status IN ('queued', 'working');
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE video_dubs; ALTER TABLE transcript_segments DROP COLUMN sung;")
