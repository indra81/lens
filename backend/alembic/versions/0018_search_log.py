"""What members search for (the search bar): who, the words, how much was found. Admins see
it on the processing page, with the searches that found nothing, to see what is missing.

Revision ID: 0018
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE search_log (
            id        bigserial PRIMARY KEY,
            at        timestamptz NOT NULL DEFAULT now(),
            user_sub  text NOT NULL,
            user_name text NOT NULL,
            query     text NOT NULL,
            videos    integer NOT NULL,   -- whole videos found (title, summary)
            moments   integer NOT NULL    -- moments found (said, shown, noted)
        );
        CREATE INDEX search_log_at ON search_log (at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE search_log")
