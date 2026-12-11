"""Song names an admin corrected on the Music page. Every stored play of the old title + artist
(compared ignoring case and outer spaces) was renamed; the analysis looks here too, so a later
Refresh or Reprocess of a video doesn't bring the old name back.

Revision ID: 0023
"""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE music_corrections (
            from_title  text NOT NULL,          -- lower(trim(title)) as detected
            from_artist text NOT NULL,          -- lower(trim(artist)), '' when unknown
            title       text NOT NULL,
            artist      text,
            created_by_name text,
            created_at  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (from_title, from_artist)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE music_corrections")
