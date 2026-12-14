-- Group scopes are hashes, never KEY material. owner=0 is a site default.
CREATE TABLE cockpit_model_preferences (
    feature text NOT NULL CHECK (feature IN ('image','chat')),
    owner_id bigint NOT NULL CHECK (owner_id >= 0),
    scope text NOT NULL,
    model text NOT NULL CHECK (length(model) <= 256),
    settings jsonb NOT NULL CHECK (jsonb_typeof(settings)='object'),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (feature,owner_id,scope,model),
    CHECK ((scope='' AND model='' AND owner_id=0)
      OR (scope ~ '^[a-f0-9]{64}$' AND length(model)>0))
);
