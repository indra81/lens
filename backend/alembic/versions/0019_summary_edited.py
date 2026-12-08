"""An admin's hand-corrected summary (the description under the title on a video page) is kept
when the summary is made again (make retag, a reprocess).

Revision ID: 0019
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN summary_edited boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE videos DROP COLUMN summary_edited")
