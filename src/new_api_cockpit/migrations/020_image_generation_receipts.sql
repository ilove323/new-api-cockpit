-- No user prompts, assets, account secrets, or raw client request IDs.
CREATE TABLE image_generation_receipts (
    source_id uuid NOT NULL,
    owner_id bigint NOT NULL CHECK (owner_id > 0),
    request_hash varchar(64) NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    input_hash varchar(64) NOT NULL CHECK (input_hash ~ '^[0-9a-f]{64}$'),
    generation uuid NOT NULL DEFAULT gen_random_uuid(),
    state text NOT NULL CHECK (state IN ('dispatched','succeeded','failed','unknown')),
    started_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    finished_at timestamptz,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (source_id, owner_id, request_hash),
    CHECK ((state = 'dispatched') = (finished_at IS NULL))
);
CREATE INDEX image_generation_receipts_expiry ON image_generation_receipts(expires_at);

