CREATE TABLE IF NOT EXISTS cockpit_admin_pats (
    source_instance_id uuid NOT NULL,
    user_id bigint NOT NULL CHECK (user_id > 0),
    ciphertext text NOT NULL CHECK (length(ciphertext) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_instance_id, user_id)
);
