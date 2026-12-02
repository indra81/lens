"""When a video last went through the full AI analysis (transcript, frames, summary, tags).

Videos marked ready before the analysis steps existed have analyzed_at NULL;
`python -m app.cli reprocess` queues exactly those.

Revision ID: 0004
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN analyzed_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE videos DROP COLUMN analyzed_at")
