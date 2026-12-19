-- Add license and public_domain_basis columns for public_domain permission status
-- These support the new "public_domain" permission status which requires both fields

ALTER TABLE sources
    ADD COLUMN IF NOT EXISTS license TEXT,
    ADD COLUMN IF NOT EXISTS public_domain_basis TEXT;

ALTER TABLE documents
    ADD COLUMN IF NOT EXISTS license TEXT,
    ADD COLUMN IF NOT EXISTS public_domain_basis TEXT;

-- Update the permission_status check constraint to include public_domain
ALTER TABLE sources
    DROP CONSTRAINT IF EXISTS sources_permission_status_check,
    ADD CONSTRAINT sources_permission_status_check
        CHECK (permission_status IN ('synthetic', 'cleared', 'pending', 'restricted', 'public_domain'));

ALTER TABLE documents
    DROP CONSTRAINT IF EXISTS documents_permission_status_check,
    ADD CONSTRAINT documents_permission_status_check
        CHECK (permission_status IN ('synthetic', 'cleared', 'pending', 'restricted', 'public_domain'));