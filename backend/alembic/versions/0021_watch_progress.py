"""Where each member left off in each video (the red bar under thumbnails, and "Watched"), like
YouTube. Saved every few seconds while a video plays; the video page resumes from it.

Revision ID: 0021
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE watch_progress (
            user_sub   text NOT NULL,
            video_id   uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            position_s real NOT NULL,
            duration_s real NOT NULL,
            watched    boolean NOT NULL DEFAULT false,   -- seen to (nearly) the end once
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_sub, video_id)
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE watch_progress")
