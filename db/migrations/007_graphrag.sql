-- GraphRAG extraction, entity resolution, community detection, and summaries.
-- PostgreSQL remains the canonical source. Neo4j is a read-optimized projection.

CREATE TABLE IF NOT EXISTS graphrag_extraction_runs (
    id BIGSERIAL PRIMARY KEY,
    manifest_path TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    chunks_seen INTEGER NOT NULL DEFAULT 0,
    chunks_extracted INTEGER NOT NULL DEFAULT 0,
    chunks_skipped INTEGER NOT NULL DEFAULT 0,
    entities_created INTEGER NOT NULL DEFAULT 0,
    relationships_created INTEGER NOT NULL DEFAULT 0,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    model TEXT,
    errors JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE IF NOT EXISTS graphrag_chunk_extractions (
    chunk_id BIGINT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    entity_count INTEGER NOT NULL DEFAULT 0,
    relationship_count INTEGER NOT NULL DEFAULT 0,
    errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    extracted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT graphrag_chunk_extractions_method_check
        CHECK (extraction_method IN ('llm', 'heuristic'))
);

CREATE TABLE IF NOT EXISTS graphrag_entities (
    id BIGSERIAL PRIMARY KEY,
    entity_key TEXT NOT NULL,
    name TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    document_char_start INTEGER NOT NULL,
    document_char_end INTEGER NOT NULL,
    evidence_text TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    canonical_entity_id BIGINT REFERENCES graphrag_entities(id) ON DELETE SET NULL,
    community_id INTEGER,
    community_assigned_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT graphrag_entities_type_check
        CHECK (entity_type IN (
            'party', 'arbitrator', 'contract_clause', 'legal_concept',
            'case_citation'
        )),
    CONSTRAINT graphrag_entities_method_check
        CHECK (extraction_method IN ('llm', 'heuristic')),
    CONSTRAINT graphrag_entities_offsets_check
        CHECK (char_start >= 0 AND char_end > char_start),
    UNIQUE (chunk_id, entity_type, entity_key, char_start)
);

CREATE INDEX IF NOT EXISTS graphrag_entities_entity_key_idx
    ON graphrag_entities (entity_key);
CREATE INDEX IF NOT EXISTS graphrag_entities_doc_id_idx
    ON graphrag_entities (doc_id);
CREATE INDEX IF NOT EXISTS graphrag_entities_canonical_idx
    ON graphrag_entities (canonical_entity_id);
CREATE INDEX IF NOT EXISTS graphrag_entities_community_idx
    ON graphrag_entities (community_id);

CREATE TABLE IF NOT EXISTS graphrag_entity_aliases (
    id BIGSERIAL PRIMARY KEY,
    canonical_entity_id BIGINT NOT NULL
        REFERENCES graphrag_entities(id) ON DELETE CASCADE,
    alias_entity_id BIGINT NOT NULL
        REFERENCES graphrag_entities(id) ON DELETE CASCADE,
    alias_name TEXT NOT NULL,
    match_type TEXT NOT NULL,
    match_score DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT graphrag_entity_aliases_match_check
        CHECK (match_type IN (
            'canonical', 'exact', 'normalized', 'llm_confirmed'
        )),
    UNIQUE (canonical_entity_id, alias_entity_id),
    UNIQUE (alias_entity_id)
);

CREATE INDEX IF NOT EXISTS graphrag_entity_aliases_canonical_idx
    ON graphrag_entity_aliases (canonical_entity_id);

CREATE TABLE IF NOT EXISTS graphrag_relationships (
    id BIGSERIAL PRIMARY KEY,
    source_entity_id BIGINT NOT NULL
        REFERENCES graphrag_entities(id) ON DELETE CASCADE,
    target_entity_id BIGINT NOT NULL
        REFERENCES graphrag_entities(id) ON DELETE CASCADE,
    relationship_type TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    document_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    document_char_start INTEGER NOT NULL,
    document_char_end INTEGER NOT NULL,
    evidence_text TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT graphrag_relationships_method_check
        CHECK (extraction_method IN ('llm', 'heuristic')),
    CONSTRAINT graphrag_relationships_offsets_check
        CHECK (char_start >= 0 AND char_end > char_start),
    UNIQUE (
        chunk_id, source_entity_id, target_entity_id, relationship_type,
        char_start
    )
);

CREATE INDEX IF NOT EXISTS graphrag_relationships_source_idx
    ON graphrag_relationships (source_entity_id);
CREATE INDEX IF NOT EXISTS graphrag_relationships_target_idx
    ON graphrag_relationships (target_entity_id);
CREATE INDEX IF NOT EXISTS graphrag_relationships_chunk_idx
    ON graphrag_relationships (chunk_id);

CREATE TABLE IF NOT EXISTS graphrag_community_runs (
    id BIGSERIAL PRIMARY KEY,
    algorithm TEXT NOT NULL,
    graph_name TEXT NOT NULL,
    community_count INTEGER NOT NULL,
    modularity DOUBLE PRECISION,
    singleton_count INTEGER NOT NULL DEFAULT 0,
    largest_community_size INTEGER NOT NULL DEFAULT 0,
    size_distribution JSONB NOT NULL DEFAULT '{}'::jsonb,
    trivial BOOLEAN NOT NULL DEFAULT FALSE,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS graphrag_communities (
    detection_run_id BIGINT NOT NULL
        REFERENCES graphrag_community_runs(id) ON DELETE CASCADE,
    community_id INTEGER NOT NULL,
    member_count INTEGER NOT NULL,
    member_entity_ids BIGINT[] NOT NULL DEFAULT '{}',
    sample_entity_names TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (detection_run_id, community_id)
);

CREATE TABLE IF NOT EXISTS graphrag_community_summaries (
    id BIGSERIAL PRIMARY KEY,
    detection_run_id BIGINT NOT NULL
        REFERENCES graphrag_community_runs(id) ON DELETE CASCADE,
    community_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    reason TEXT,
    member_count INTEGER NOT NULL DEFAULT 0,
    member_entity_ids BIGINT[] NOT NULL DEFAULT '{}',
    source_chunk_ids BIGINT[] NOT NULL DEFAULT '{}',
    source_doc_ids TEXT[] NOT NULL DEFAULT '{}',
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    citation_validation_errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    llm_used BOOLEAN NOT NULL DEFAULT FALSE,
    model TEXT,
    summary_embedding vector(384),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT graphrag_community_summaries_status_check
        CHECK (status IN (
            'summarized_llm', 'summarized_extractive',
            'too_small_to_summarize', 'error'
        )),
    UNIQUE (detection_run_id, community_id)
);

CREATE INDEX IF NOT EXISTS graphrag_community_summaries_embedding_idx
    ON graphrag_community_summaries
    USING hnsw (summary_embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS graphrag_community_summaries_run_idx
    ON graphrag_community_summaries (detection_run_id);
