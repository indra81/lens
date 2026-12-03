"""Tag merging that sticks: aliases for merged-away names, and pairs marked "not duplicates".

Revision ID: 0007
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        -- After "Alien" is merged into "Aliens", the slug "alien" points here, so a later video
        -- (AI or member) tagged "Alien" gets "Aliens" instead of bringing the old tag back.
        CREATE TABLE tag_aliases (
            slug       text PRIMARY KEY,
            tag_id     integer NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX tag_aliases_tag_idx ON tag_aliases (tag_id);

        -- Look-alike tags an admin said are different (e.g. "World War I" / "World War II"),
        -- so the duplicates list stops suggesting them. Stored with tag_a < tag_b.
        CREATE TABLE tag_distinct (
            tag_a      integer NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            tag_b      integer NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tag_a, tag_b),
            CHECK (tag_a < tag_b)
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE tag_distinct, tag_aliases")
