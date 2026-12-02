"""Videos removed from Drive: hidden, kept for a while so notes survive a temporary move.

Revision ID: 0003
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE videos ADD COLUMN removed_at timestamptz;   -- set when the file left the Drive folder
        CREATE INDEX videos_md5_active_idx ON videos (md5_checksum) WHERE removed_at IS NULL;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX videos_md5_active_idx; ALTER TABLE videos DROP COLUMN removed_at;")
