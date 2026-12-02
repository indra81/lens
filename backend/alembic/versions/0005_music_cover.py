"""Album art and MusicBrainz link for identified music.

Revision ID: 0005
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE music_tracks
            ADD COLUMN cover_path text,                 -- album art in the media folder
            ADD COLUMN musicbrainz_release_group text;  -- the album on musicbrainz.org
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE music_tracks DROP COLUMN cover_path, DROP COLUMN musicbrainz_release_group")
