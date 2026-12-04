"""Deletes tags no video uses any more: re-analysing a video replaced its tags and left the
old ones behind. Tags in a merge or a "different" pair stay. From now on the worker cleans up
after each re-analysis (services.delete_unused_tags).

Revision ID: 0008
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM tags t
        WHERE NOT EXISTS (SELECT 1 FROM video_tags vt WHERE vt.tag_id = t.id)
          AND NOT EXISTS (SELECT 1 FROM tag_aliases a WHERE a.tag_id = t.id)
          AND NOT EXISTS (SELECT 1 FROM tag_distinct d WHERE t.id IN (d.tag_a, d.tag_b))
        """
    )


def downgrade() -> None:
    pass  # the deleted tags had no videos; nothing to restore
