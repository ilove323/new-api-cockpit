-- Keep existing registrations and ciphertext readable. This is one per-user
-- store; cockpit_admin_pats is its historical name, not a role restriction.
ALTER TABLE cockpit_admin_pats
    ADD COLUMN credential_origin text NOT NULL DEFAULT 'registered'
        CHECK (credential_origin IN ('registered', 'issued')),
    ADD COLUMN generation_id uuid,
    ADD COLUMN token_hash varchar(64),
    ADD COLUMN token_hint varchar(4),
    ADD COLUMN upstream_token_id bigint,
    ADD COLUMN scopes jsonb NOT NULL DEFAULT '[]',
    ADD COLUMN expires_at bigint NOT NULL DEFAULT 0,
    ADD COLUMN state text NOT NULL DEFAULT 'active'
        CHECK (state IN ('pending', 'active', 'blocked')),
    ADD COLUMN created_by bigint,
    ADD COLUMN created_by_name text,
    ADD COLUMN audit_recorded boolean NOT NULL DEFAULT false;

ALTER TABLE cockpit_admin_pats ADD CONSTRAINT cockpit_user_pat_issuance_metadata
    CHECK (credential_origin <> 'issued' OR (
        generation_id IS NOT NULL AND token_hash IS NOT NULL
        AND token_hash ~ '^[0-9a-f]{64}$' AND token_hint IS NOT NULL
        AND token_hint ~ '^[A-Za-z0-9]{4}$' AND expires_at = 0
        AND created_by IS NOT NULL AND created_by > 0
        AND created_by_name IS NOT NULL
    ));
