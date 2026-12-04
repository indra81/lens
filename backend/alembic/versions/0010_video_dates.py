"""Dates mentioned in videos, for the timeline.

Years are integers: negative for BC (no year 0: 1 BC is -1). A span (World War I) has
year_from < year_to; a single year or day has both the same. month/day only for exact dates.

Revision ID: 0010
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE video_dates (
            id         bigserial PRIMARY KEY,
            video_id   uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            year_from  integer NOT NULL,
            year_to    integer NOT NULL,
            month      smallint CHECK (month BETWEEN 1 AND 12),
            day        smallint CHECK (day BETWEEN 1 AND 31),
            precision  text NOT NULL CHECK (precision IN ('day', 'month', 'year', 'decade', 'century', 'millennium')),
            label      text NOT NULL,          -- as the video puts it: "14 July 1789", "the 1300s"
            event      text NOT NULL,          -- what happened then, a few words
            t_s        double precision,       -- where in the video it comes up
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK (year_to >= year_from)
        );
        CREATE INDEX video_dates_years ON video_dates (year_from, year_to);
        CREATE INDEX video_dates_video ON video_dates (video_id);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE video_dates")
