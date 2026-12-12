-- Before 015 the schedule form encoded one yuan as 500000 integer units.
-- Recover the original RMB amount. Only future occurrences use the new rule.
-- Do not touch deleted rules, frozen runs, or edits made during the 015 trial.
UPDATE quota_schedule_rules
SET amount=trim_scale(amount_units::numeric / 500000),
    currency='CNY', amount_units=NULL, version=version+1, updated_at=now()
WHERE deleted_at IS NULL AND currency IS NULL AND amount_units IS NOT NULL
  AND updated_at <= (SELECT applied_at FROM schema_migrations
                     WHERE version='015_schedule_currency.sql');

-- balance.initialize converts eligible ledger settings with the site's
-- read-only New API quote in this transaction, before recording version 016.
