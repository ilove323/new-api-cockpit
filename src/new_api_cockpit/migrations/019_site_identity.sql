-- Stable source identity and a key verifier only. No secrets or derived keys.
CREATE TABLE cockpit_site_identity (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  source_id uuid NOT NULL,
  key_version smallint NOT NULL CHECK (key_version = 1),
  verifier text NOT NULL,
  legacy_binding text,
  created_at timestamptz NOT NULL DEFAULT now()
);
