"""Search words for topics: other names and everyday words people would search for a topic by
("UFO": flying saucer, spaceship, alien craft). Gemini writes them once per topic
(related_at); the Topics page and topic lookups match them as well as the name.

Revision ID: 0026
"""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tags ADD COLUMN related text, ADD COLUMN related_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE tags DROP COLUMN related, DROP COLUMN related_at")
