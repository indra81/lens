"""Initial schema: videos, processing jobs, analysis results, tags, notes, embeddings.

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

EMBEDDING_DIM = 384  # BAAI/bge-small-en-v1.5


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.execute(
        """
        CREATE TABLE videos (
            id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            drive_file_id       text NOT NULL UNIQUE,
            drive_resource_key  text,
            title               text NOT NULL DEFAULT '',
            description         text,
            telegram_channel    text,
            telegram_message_id bigint,
            posted_at           timestamptz,
            md5_checksum        text,
            duplicate_of        uuid REFERENCES videos(id) ON DELETE SET NULL,
            mime_type           text,
            size_bytes          bigint,
            duration_s          real,
            width               integer,
            height              integer,
            status              text NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
            summary             text,
            thumbnail_path      text,          -- small poster frame for the video grid
            error               text,
            created_at          timestamptz NOT NULL DEFAULT now(),
            updated_at          timestamptz NOT NULL DEFAULT now(),
            processed_at        timestamptz,
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
                setweight(to_tsvector('english', coalesce(summary, '')), 'B')
            ) STORED
        );
        CREATE INDEX videos_md5_idx ON videos (md5_checksum);
        CREATE INDEX videos_status_idx ON videos (status);
        CREATE INDEX videos_posted_idx ON videos (posted_at DESC NULLS LAST);
        CREATE INDEX videos_tsv_idx ON videos USING gin (tsv);

        -- Work queue (claimed with FOR UPDATE SKIP LOCKED, no Redis needed)
        CREATE TABLE jobs (
            id           bigserial PRIMARY KEY,
            video_id     uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            kind         text NOT NULL DEFAULT 'process',
            status       text NOT NULL DEFAULT 'queued'
                         CHECK (status IN ('queued', 'running', 'done', 'failed')),
            attempts     integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL DEFAULT 3,
            run_after    timestamptz NOT NULL DEFAULT now(),
            locked_at    timestamptz,
            locked_by    text,
            last_error   text,
            created_at   timestamptz NOT NULL DEFAULT now(),
            finished_at  timestamptz
        );
        CREATE INDEX jobs_ready_idx ON jobs (run_after, id) WHERE status = 'queued';
        CREATE UNIQUE INDEX jobs_one_active_idx ON jobs (video_id, kind)
            WHERE status IN ('queued', 'running');

        CREATE TABLE transcript_segments (
            id          bigserial PRIMARY KEY,
            video_id    uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            start_s     real NOT NULL,
            end_s       real NOT NULL,
            text        text NOT NULL,
            language    text,            -- ISO code of the spoken language
            translation text,            -- English translation when language != 'en'
            tsv tsvector GENERATED ALWAYS AS (
                to_tsvector('english', coalesce(text, '') || ' ' || coalesce(translation, ''))
            ) STORED
        );
        CREATE INDEX transcript_video_idx ON transcript_segments (video_id, start_s);
        CREATE INDEX transcript_tsv_idx ON transcript_segments USING gin (tsv);

        -- Analysed keyframes. screenshot_path is set only when the frame shows text.
        CREATE TABLE frames (
            id              bigserial PRIMARY KEY,
            video_id        uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            t_s             real NOT NULL,
            has_text        boolean NOT NULL DEFAULT false,
            ocr_text        text,
            description     text,
            screenshot_path text,
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', coalesce(ocr_text, '')), 'A') ||
                setweight(to_tsvector('english', coalesce(description, '')), 'B')
            ) STORED
        );
        CREATE INDEX frames_video_idx ON frames (video_id, t_s);
        CREATE INDEX frames_tsv_idx ON frames USING gin (tsv);

        CREATE TABLE music_tracks (
            id         bigserial PRIMARY KEY,
            video_id   uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            start_s    real,
            end_s      real,
            title      text,
            artist     text,
            album      text,
            source     text NOT NULL,     -- 'acoustid', 'audd', 'member', ...
            confidence real
        );
        CREATE INDEX music_video_idx ON music_tracks (video_id);

        CREATE TABLE tags (
            id         serial PRIMARY KEY,
            slug       text NOT NULL UNIQUE,
            name       text NOT NULL,
            kind       text NOT NULL DEFAULT 'topic'
                       CHECK (kind IN ('topic', 'person', 'place', 'landmark', 'event', 'period', 'other')),
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX tags_name_trgm_idx ON tags USING gin (name gin_trgm_ops);

        CREATE TABLE video_tags (
            id              bigserial PRIMARY KEY,
            video_id        uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            tag_id          integer NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            source          text NOT NULL CHECK (source IN ('ai', 'member')),
            t_s             real,          -- first moment the tag applies, if known
            created_by      text,          -- Keycloak user id (member tags)
            created_by_name text,
            created_at      timestamptz NOT NULL DEFAULT now(),
            UNIQUE (video_id, tag_id, source)
        );
        CREATE INDEX video_tags_tag_idx ON video_tags (tag_id);

        CREATE TABLE notes (
            id          bigserial PRIMARY KEY,
            video_id    uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            t_s         real,
            body        text NOT NULL CHECK (length(body) BETWEEN 1 AND 10000),
            author_sub  text NOT NULL,
            author_name text NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            updated_at  timestamptz NOT NULL DEFAULT now(),
            tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', body)) STORED
        );
        CREATE INDEX notes_video_idx ON notes (video_id, created_at);
        CREATE INDEX notes_tsv_idx ON notes USING gin (tsv);

        -- Text chunks + embeddings for semantic search, "related moments" and Ask AI
        CREATE TABLE chunks (
            id          bigserial PRIMARY KEY,
            video_id    uuid NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            source_type text NOT NULL CHECK (source_type IN ('transcript', 'frame', 'summary', 'note')),
            start_s     real,
            end_s       real,
            text        text NOT NULL,
            embedding   vector(%d) NOT NULL
        );
        CREATE INDEX chunks_video_idx ON chunks (video_id);
        CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
        """
        % EMBEDDING_DIM
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS chunks, notes, video_tags, tags, music_tracks, frames,
            transcript_segments, jobs, videos CASCADE;
        """
    )
