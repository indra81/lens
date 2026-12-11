"""Watch history for admins: watch_progress (one row per member and video) also keeps the
member's name, when they first opened the video, and which translation they last watched it
with (lang, NULL = the original; dubbed = with the spoken translation).

Revision ID: 0027
"""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE watch_progress
            ADD COLUMN user_name  text,
            ADD COLUMN lang       text,
            ADD COLUMN dubbed     boolean NOT NULL DEFAULT false,
            ADD COLUMN started_at timestamptz;
        UPDATE watch_progress SET started_at = updated_at;
        ALTER TABLE watch_progress
            ALTER COLUMN started_at SET DEFAULT now(),
            ALTER COLUMN started_at SET NOT NULL;
        -- Names for rows saved before: the member's latest name in the search or admin log.
        UPDATE watch_progress w SET user_name = n.name FROM (
            SELECT DISTINCT ON (sub) sub, name FROM (
                SELECT user_sub AS sub, user_name AS name, at FROM search_log
                UNION ALL SELECT actor_sub, actor_name, at FROM admin_audit) x
            ORDER BY sub, at DESC) n
        WHERE n.sub = w.user_sub;
        CREATE INDEX watch_progress_updated ON watch_progress (updated_at DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP INDEX watch_progress_updated;"
        " ALTER TABLE watch_progress DROP COLUMN user_name, DROP COLUMN lang, DROP COLUMN dubbed,"
        " DROP COLUMN started_at"
    )
