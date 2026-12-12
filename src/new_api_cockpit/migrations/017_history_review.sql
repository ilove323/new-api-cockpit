-- Monitor-only signing material shared by the web workers. Generating it once
-- here keeps the comparison endpoint read-only, including across restarts.
CREATE TABLE balance_history_seal (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    secret bytea NOT NULL DEFAULT (uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()))
);
INSERT INTO balance_history_seal DEFAULT VALUES;
CREATE TABLE balance_history_revisions (
    id bigserial PRIMARY KEY,
    reviewed_at timestamptz NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now(),
    operator_id bigint NOT NULL,
    username text NOT NULL,
    scope_id integer NOT NULL REFERENCES balance_scopes(id),
    changes jsonb NOT NULL
);
