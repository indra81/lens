"""When a video was first published (on the channel), where known: imported from a list of
upload dates (`make import-dates`) or set by an admin on the video page ('manual', which an
import never overwrites). Lists sort by it, falling back to posted_at (when the file reached
Google Drive).

Revision ID: 0025
"""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE videos
            ADD COLUMN uploaded_on        date,
            ADD COLUMN uploaded_on_source text CHECK (uploaded_on_source IN ('import', 'manual'))
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE videos DROP COLUMN uploaded_on, DROP COLUMN uploaded_on_source")
