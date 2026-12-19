CREATE INDEX chunks_embedding_hnsw_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE INDEX chunks_document_id_idx ON chunks (document_id);
CREATE INDEX documents_source_id_idx ON documents (source_id);
CREATE INDEX documents_permission_status_idx ON documents (permission_status);
CREATE INDEX ingestion_runs_started_at_idx ON ingestion_runs (started_at DESC);
