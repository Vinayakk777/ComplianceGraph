CREATE TABLE IF NOT EXISTS graph_projection (
    document_id BIGINT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    projected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    chunk_count INTEGER NOT NULL DEFAULT 0,
    relationship_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'projected',
    CONSTRAINT graph_projection_status_check
        CHECK (status IN ('projected', 'partial', 'failed'))
);
