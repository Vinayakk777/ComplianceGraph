-- Extend GraphRAG entity_type CHECK constraint with the compliance vocabulary.
-- Legacy arbitration values remain allowed for backward compatibility with
-- existing synthetic rows and stored data.

ALTER TABLE graphrag_entities
    DROP CONSTRAINT IF EXISTS graphrag_entities_type_check;

ALTER TABLE graphrag_entities
    ADD CONSTRAINT graphrag_entities_type_check
        CHECK (entity_type IN (
            'party', 'arbitrator', 'contract_clause', 'legal_concept',
            'case_citation',
            'Circular', 'Notification', 'Section', 'HSN', 'Rule'
        ));
