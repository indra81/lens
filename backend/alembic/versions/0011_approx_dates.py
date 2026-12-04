"""Approximate dates ("10,000 years ago"): precision "approx".

Revision ID: 0011
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE video_dates DROP CONSTRAINT video_dates_precision_check")
    op.execute(
        "ALTER TABLE video_dates ADD CONSTRAINT video_dates_precision_check CHECK (precision IN"
        " ('day', 'month', 'year', 'decade', 'century', 'millennium', 'approx'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM video_dates WHERE precision = 'approx'")
    op.execute("ALTER TABLE video_dates DROP CONSTRAINT video_dates_precision_check")
    op.execute(
        "ALTER TABLE video_dates ADD CONSTRAINT video_dates_precision_check CHECK (precision IN"
        " ('day', 'month', 'year', 'decade', 'century', 'millennium'))"
    )
