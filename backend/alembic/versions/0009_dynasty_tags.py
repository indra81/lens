"""Tag kind "dynasty": dynasties, royal houses and ruling families.

Revision ID: 0009
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

KINDS = "'topic', 'person', 'place', 'landmark', 'event', 'period', 'dynasty', 'other'"
OLD_KINDS = "'topic', 'person', 'place', 'landmark', 'event', 'period', 'other'"


def upgrade() -> None:
    op.execute("ALTER TABLE tags DROP CONSTRAINT tags_kind_check")
    op.execute(f"ALTER TABLE tags ADD CONSTRAINT tags_kind_check CHECK (kind IN ({KINDS}))")


def downgrade() -> None:
    op.execute("UPDATE tags SET kind = 'other' WHERE kind = 'dynasty'")
    op.execute("ALTER TABLE tags DROP CONSTRAINT tags_kind_check")
    op.execute(f"ALTER TABLE tags ADD CONSTRAINT tags_kind_check CHECK (kind IN ({OLD_KINDS}))")
