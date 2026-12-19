CREATE EXTENSION IF NOT EXISTS pg_trgm;

ALTER TABLE chunks
    ADD COLUMN IF NOT EXISTS tsv tsvector
        GENERATED ALWAYS AS (
            setweight(to_tsvector('english', coalesce(text, '')), 'A')
        ) STORED;

CREATE INDEX IF NOT EXISTS chunks_tsv_gin_idx
    ON chunks USING gin (tsv);
