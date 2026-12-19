CREATE TABLE sources (
    id BIGSERIAL PRIMARY KEY,
    source_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    court TEXT NOT NULL,
    base_url TEXT,
    terms_url TEXT,
    permission_status TEXT NOT NULL,
    attribution_text TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT sources_permission_status_check
        CHECK (permission_status IN ('synthetic', 'cleared', 'pending', 'restricted'))
);

CREATE TABLE documents (
    id BIGSERIAL PRIMARY KEY,
    doc_id TEXT UNIQUE NOT NULL,
    source_id BIGINT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    source_type TEXT NOT NULL,
    court TEXT NOT NULL,
    title TEXT NOT NULL,
    case_number TEXT,
    neutral_citation TEXT,
    decision_date DATE,
    bench TEXT,
    doc_class TEXT NOT NULL,
    language TEXT NOT NULL,
    source_url TEXT,
    raw_path TEXT NOT NULL,
    raw_format TEXT NOT NULL,
    raw_sha256 TEXT NOT NULL,
    text TEXT NOT NULL,
    text_sha256 TEXT NOT NULL,
    permission_status TEXT NOT NULL,
    permission_ref TEXT,
    attribution_text TEXT,
    synthetic_notice TEXT,
    notes TEXT,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT documents_permission_status_check
        CHECK (permission_status IN ('synthetic', 'cleared', 'pending', 'restricted'))
);

CREATE TABLE chunks (
    id BIGSERIAL PRIMARY KEY,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    text TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    embedding vector(384) NOT NULL,
    embedding_model TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, ordinal),
    CONSTRAINT chunks_offsets_check CHECK (char_start >= 0 AND char_end > char_start)
);

CREATE TABLE ingestion_runs (
    id BIGSERIAL PRIMARY KEY,
    manifest_path TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    docs_seen INTEGER NOT NULL DEFAULT 0,
    docs_inserted INTEGER NOT NULL DEFAULT 0,
    docs_updated INTEGER NOT NULL DEFAULT 0,
    docs_skipped INTEGER NOT NULL DEFAULT 0,
    errors JSONB NOT NULL DEFAULT '[]'::jsonb
);
