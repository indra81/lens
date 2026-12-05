"""Audit log of admin actions: moderating other members' notes and tags, merging tags,
reprocessing videos, dropping translations.

Revision ID: 0013
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE admin_audit (
            id          bigserial PRIMARY KEY,
            at          timestamptz NOT NULL DEFAULT now(),
            actor_sub   text NOT NULL,
            actor_name  text NOT NULL,
            action      text NOT NULL,              -- e.g. note.delete, tag.merge, video.reprocess
            target      text,                       -- what it was done to, readable
            details     jsonb NOT NULL DEFAULT '{}'  -- e.g. the deleted note's text
        );
        CREATE INDEX admin_audit_at ON admin_audit (at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE admin_audit")
