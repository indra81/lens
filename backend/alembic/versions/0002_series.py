"""Series: videos grouped by the Drive sub folder they live in.

Revision ID: 0002
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE series (
            id               serial PRIMARY KEY,
            drive_folder_id  text UNIQUE,          -- NULL for series created by hand
            name             text NOT NULL,
            slug             text NOT NULL UNIQUE,
            description      text,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now()
        );

        ALTER TABLE videos
            ADD COLUMN series_id integer REFERENCES series(id) ON DELETE SET NULL,
            ADD COLUMN episode   integer;          -- parsed from the file name; NULL = unknown
        CREATE INDEX videos_series_idx ON videos (series_id, episode);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE videos DROP COLUMN episode, DROP COLUMN series_id;
        DROP TABLE series;
        """
    )
