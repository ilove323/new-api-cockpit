-- Existing rules are fixed in New API quota units. Never infer their currency.
ALTER TABLE quota_schedule_rules
    ADD COLUMN amount numeric,
    ADD COLUMN currency text,
    ALTER COLUMN amount_units DROP NOT NULL,
    ADD CONSTRAINT quota_schedule_amount_kind CHECK (
        (amount_units IS NOT NULL AND amount IS NULL AND currency IS NULL)
        OR
        (amount_units IS NULL AND amount IS NOT NULL AND amount > 0 AND amount <= 1000000000
            AND currency IS NOT NULL AND currency IN ('CNY', 'USD'))
    );
