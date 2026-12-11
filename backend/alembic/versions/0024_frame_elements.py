"""Frames: the visible elements Gemini lists (objects, symbols, logos, artworks, animals, small
background details), and screenshots members add themselves (source 'member', with their own
note). Search covers the elements, the note and the key visual's name too.

Revision ID: 0024
"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE frames
            ADD COLUMN elements      text,          -- comma-separated, from the analysis
            ADD COLUMN elements_at   timestamptz,   -- when the elements were listed (NULL: not yet)
            ADD COLUMN source        text NOT NULL DEFAULT 'ai' CHECK (source IN ('ai', 'member')),
            ADD COLUMN note          text,          -- what the member says it shows
            ADD COLUMN added_by      text,
            ADD COLUMN added_by_name text,
            ADD COLUMN added_at      timestamptz;
        ALTER TABLE frames DROP COLUMN tsv;
        ALTER TABLE frames ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
            setweight(to_tsvector('english', coalesce(ocr_text, '') || ' ' || coalesce(note, '')), 'A')
            || setweight(to_tsvector('english', coalesce(subject, '') || ' ' || coalesce(elements, '')), 'A')
            || setweight(to_tsvector('english', coalesce(description, '')), 'B')
        ) STORED;
        CREATE INDEX frames_tsv_idx ON frames USING gin (tsv);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE frames DROP COLUMN tsv;
        ALTER TABLE frames ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
            setweight(to_tsvector('english', coalesce(ocr_text, '')), 'A')
            || setweight(to_tsvector('english', coalesce(description, '')), 'B')
        ) STORED;
        CREATE INDEX frames_tsv_idx ON frames USING gin (tsv);
        DELETE FROM frames WHERE source = 'member';
        ALTER TABLE frames DROP COLUMN elements, DROP COLUMN elements_at, DROP COLUMN source,
            DROP COLUMN note, DROP COLUMN added_by, DROP COLUMN added_by_name, DROP COLUMN added_at;
        """
    )
