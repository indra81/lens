"""Which version of the analysis a video had, so videos analysed before an improvement (the
fixes for passages Gemini refuses) are refreshed in the background the first time someone
watches them: only lines and slides that are new get added, the rest is kept.

Revision ID: 0016
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN analysis_version smallint NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE videos DROP COLUMN analysis_version")
