"""Key visuals: what notable thing a frame shows (a statue, landmark, place, artifact...).

Revision ID: 0006
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE frames
            ADD COLUMN subject text,        -- e.g. "Statue of Liberty"; NULL when nothing notable
            ADD COLUMN subject_kind text;   -- landmark, statue, place, artifact, artwork, map, event
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE frames DROP COLUMN subject, DROP COLUMN subject_kind")
