-- Monitor DB only. No destination, credentials, message or server response.
-- A new manual or scheduled check is a new event, even on the same day.
ALTER TABLE balance_alerts ADD COLUMN notification_event_id uuid NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE notification_settings ADD COLUMN last_delivery_id uuid;
CREATE TABLE notification_deliveries (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  channel text NOT NULL REFERENCES notification_settings(channel),
  config_version bigint NOT NULL,
  scope_id integer REFERENCES balance_scopes(id),
  event_id uuid,
  claimed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz,
  outcome text NOT NULL DEFAULT 'unknown'
    CHECK (outcome IN ('unknown','sent','failed','superseded')),
  CHECK ((scope_id IS NULL) = (event_id IS NULL)),
  -- Test messages have no event, and only an explicit test starts one.
  UNIQUE (event_id,channel)
);
