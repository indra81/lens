"""Where place and landmark topics are on Earth, for the Map page. Gemini looks the names up
once (geo_source 'ai'); an admin can move a pin or take it off the map ('manual'), which the
lookup never overwrites. geo_checked_at set and no lat/lon: not on Earth (Jupiter, Atlantis).

Revision ID: 0022
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE tags
            ADD COLUMN lat            double precision,
            ADD COLUMN lon            double precision,
            ADD COLUMN geo_precision  text CHECK (geo_precision IN ('country', 'region', 'city', 'site')),
            ADD COLUMN geo_source     text CHECK (geo_source IN ('ai', 'manual')),
            ADD COLUMN geo_checked_at timestamptz;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE tags DROP COLUMN lat, DROP COLUMN lon, DROP COLUMN geo_precision,"
        " DROP COLUMN geo_source, DROP COLUMN geo_checked_at"
    )
