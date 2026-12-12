"""Fresh and versioned monitoring upgrades; data must survive repeat startup."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from psycopg.errors import DuplicateTable

from database import isolated_schema
from new_api_cockpit import balance, ledger_money, notifications

MIGRATIONS = sorted(Path(balance.__file__).with_name("migrations").glob("[0-9]*.sql"))


@unittest.skipUnless(
    os.environ.get("MONITOR_DATABASE_URL"), "Requires disposable PostgreSQL"
)
class MigrationTest(unittest.TestCase):
    def apply_prefix(self, connect, count):
        with connect() as conn:
            conn.execute(
                "CREATE TABLE schema_migrations(version text PRIMARY KEY,applied_at timestamptz NOT NULL DEFAULT now())"
            )
            for file in MIGRATIONS[:count]:
                conn.execute(file.read_text())
                conn.execute(
                    "INSERT INTO schema_migrations(version) VALUES(%s)", (file.name,)
                )
            conn.execute(
                "INSERT INTO balance_settings(id,start_month,budget) VALUES(1,'2026-01-01',1234)"
            )
            conn.execute(
                "INSERT INTO balance_months(month,amount) VALUES('2026-01-01',12.345678)"
            )

    def verify(self, connect, *, expected_budget=154.25):
        ledger = ledger_money.LedgerMoney.from_options({"USDExchangeRate": "8"})
        with (
            patch.object(balance, "connect", connect),
            patch.object(ledger_money, "load", return_value=ledger),
        ):
            balance.initialize()
            balance.initialize()
            balance.require_schema()
        with connect() as conn:
            self.assertEqual(
                {
                    r["version"]
                    for r in conn.execute("SELECT version FROM schema_migrations")
                },
                {f.name for f in MIGRATIONS},
            )
            self.assertEqual(
                conn.execute(
                    "SELECT budget FROM balance_settings WHERE id=1"
                ).fetchone()["budget"],
                expected_budget,
            )

    def test_fresh_schema_is_idempotent(self):
        with isolated_schema() as connect, patch.object(balance, "connect", connect):
            balance.initialize()
            with connect() as conn:
                conn.execute("UPDATE balance_settings SET budget=1234 WHERE id=1")
            self.verify(connect, expected_budget=1234)

    def test_each_recorded_prefix_upgrades_without_reset(self):
        for count in range(1, len(MIGRATIONS)):
            with (
                self.subTest(last=MIGRATIONS[count - 1].name),
                isolated_schema() as connect,
            ):
                self.apply_prefix(connect, count)
                # Inserted after this prefix: 016 must not convert it again.
                converted = any(
                    p.name == "016_legacy_cny.sql" for p in MIGRATIONS[:count]
                )
                self.verify(connect, expected_budget=1234 if converted else 154.25)
                with connect() as conn:
                    self.assertEqual(
                        str(
                            conn.execute(
                                "SELECT amount FROM balance_months"
                            ).fetchone()["amount"]
                        ),
                        "12.345678",
                    )

    def test_016_upgrade_is_atomic_and_does_not_resend_an_unconfirmed_delivery(self):
        with (
            isolated_schema() as connect,
            patch.object(balance, "connect", connect),
            patch.object(
                ledger_money,
                "load",
                return_value=ledger_money.LedgerMoney.from_options({}),
            ),
            patch.object(notifications.CHANNELS["email"], "send") as send,
        ):
            self.apply_prefix(connect, 16)
            with connect() as c:
                c.execute("""UPDATE balance_settings SET enabled=true,threshold=5;
                    UPDATE notification_settings SET enabled=true,version=7 WHERE channel='email';
                    INSERT INTO balance_alerts(scope_id,spent,budget,threshold,remaining)
                        VALUES(1,1233,1234,5,1);
                    CREATE TABLE notification_deliveries (fixture boolean)""")
            # Force a failure late in 018, after the 017 migration and both ALTERs.
            with self.assertRaises(DuplicateTable):
                balance.initialize()
            with connect() as c:
                self.assertIsNone(
                    c.execute(
                        "SELECT to_regclass('balance_history_revisions') AS r"
                    ).fetchone()["r"]
                )
                self.assertEqual(
                    c.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()[
                        "n"
                    ],
                    16,
                )
                c.execute("DROP TABLE notification_deliveries")
            self.verify(connect, expected_budget=1234)
            with connect() as c:
                alert = c.execute(
                    "SELECT notification_event_id,remaining FROM balance_alerts WHERE scope_id=1"
                ).fetchone()
                self.assertEqual(alert["remaining"], 1)
                self.assertIsNotNone(alert["notification_event_id"])
                self.assertEqual(
                    c.execute("SELECT * FROM notification_deliveries").fetchall(), []
                )
            send.assert_not_called()
            # Losing the receipt after a successful handoff must not make
            # restarting an upgrade a way to reissue that event.
            send.side_effect = TimeoutError
            notifications.deliver(event_id=alert["notification_event_id"])
            send.assert_called_once()
            balance.initialize()
            notifications.deliver(event_id=alert["notification_event_id"])
            send.assert_called_once()
            with connect() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT event_id,config_version,outcome FROM notification_deliveries"
                    ).fetchall(),
                    [
                        {
                            "event_id": alert["notification_event_id"],
                            "config_version": 7,
                            "outcome": "unknown",
                        }
                    ],
                )

    def test_trial_preserves_later_edits_and_converts_old_inputs_once(self):
        ledger = ledger_money.LedgerMoney.from_options(
            {"USDExchangeRate": "6.8", "QuotaPerUnit": "1000000"}
        )
        with isolated_schema() as connect, patch.object(balance, "connect", connect):
            self.apply_prefix(connect, 15)
            with connect() as c:
                c.execute("""UPDATE balance_settings SET budget=680,threshold=68,enabled=true,
                    updated_at=now()-interval '1 day';
                    INSERT INTO balance_settings(id,scope_id,start_month,budget,threshold,version,updated_at)
                        VALUES (2,2,'2026-01-01',68,10,4,now()+interval '1 second');
                    INSERT INTO balance_state(id,scope_id,version,archived_amount,current_amount,remaining)
                        VALUES(1,1,1,12.345678,180,487.654322);
                    INSERT INTO balance_alerts(scope_id,spent,budget,threshold,remaining)
                        VALUES (1,192.345678,680,68,487.654322);
                    INSERT INTO quota_schedule_rules(period,operation,amount_units,executor_user_id,
                        executor_username,created_by_user_id,updated_at)
                        VALUES ('weekly','add',50000000,1,'fixture',1,now()-interval '1 day');
                    INSERT INTO quota_schedule_rules(period,operation,amount,currency,executor_user_id,
                        executor_username,created_by_user_id)
                        VALUES ('weekly','subtract',11,'USD',1,'fixture',1)""")
                latest = c.execute(
                    "SELECT * FROM balance_settings WHERE id=2"
                ).fetchone()
            with patch.object(
                ledger_money,
                "load",
                return_value=ledger_money.LedgerMoney.from_options(
                    {"USDExchangeRate": "0"}
                ),
            ):
                with self.assertRaises(ValueError):
                    balance.initialize()
            with connect() as c:
                self.assertEqual(
                    c.execute(
                        "SELECT amount_units FROM quota_schedule_rules WHERE id=1"
                    ).fetchone()["amount_units"],
                    50000000,
                )
                self.assertEqual(
                    c.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()[
                        "n"
                    ],
                    15,
                )
            with patch.object(ledger_money, "load", return_value=ledger) as load:
                balance.initialize()
                balance.initialize()
                load.assert_called_once()
            with connect() as c:
                self.assertEqual(
                    c.execute("SELECT * FROM balance_settings WHERE id=2").fetchone(),
                    latest,
                )
                row = c.execute("SELECT * FROM balance_settings WHERE id=1").fetchone()
                self.assertEqual(
                    (row["budget"], row["threshold"], row["version"]), (200, 20, 2)
                )
                self.assertEqual(
                    ledger.view(row, "budget")["amounts"]["CNY"]["budget"], 680
                )
                self.assertEqual(
                    c.execute(
                        "SELECT count(*) AS n FROM balance_settings_audit"
                    ).fetchone()["n"],
                    1,
                )
                state = c.execute("SELECT * FROM balance_state WHERE id=1").fetchone()
                self.assertEqual(str(state["remaining"]), "7.654322")
                self.assertEqual(state["version"], row["version"])
                alert = c.execute(
                    "SELECT * FROM balance_alerts WHERE scope_id=1"
                ).fetchone()
                self.assertEqual(
                    (alert["remaining"], alert["threshold"]), (state["remaining"], 20)
                )
                self.assertEqual(str(alert["spent"]), "192.345678")
                self.assertEqual(
                    c.execute(
                        "SELECT amount,currency FROM quota_schedule_rules ORDER BY id"
                    ).fetchall(),
                    [
                        {"amount": 100, "currency": "CNY"},
                        {"amount": 11, "currency": "USD"},
                    ],
                )

    def test_old_dingtalk_credentials_are_not_misused_as_a_webhook(self):
        with isolated_schema() as connect:
            self.apply_prefix(connect, 3)
            with connect() as conn:
                conn.execute(
                    "CREATE TABLE notification_dingtalk_settings(id integer PRIMARY KEY,secret_encrypted text)"
                )
                conn.execute(
                    "UPDATE notification_settings SET channel='dingtalk_app',enabled=true WHERE id=1"
                )
            self.verify(connect)
            with connect() as conn:
                config = conn.execute(
                    "SELECT * FROM notification_settings WHERE channel='dingtalk_webhook'"
                ).fetchone()
                self.assertEqual(config["channel"], "dingtalk_webhook")
                self.assertFalse(config["enabled"])
                self.assertIsNone(
                    conn.execute(
                        "SELECT to_regclass('notification_dingtalk_settings') AS name"
                    ).fetchone()["name"]
                )

    def test_independent_notifications_preserve_existing_selection_and_credentials(
        self,
    ):
        for selected, enabled in [
            ("feishu_app", True),
            ("dingtalk_webhook", True),
            ("feishu_app", False),
        ]:
            with (
                self.subTest(channel=selected, enabled=enabled),
                isolated_schema() as connect,
            ):
                self.apply_prefix(connect, 10)
                with connect() as conn:
                    conn.execute(
                        """UPDATE notification_settings SET channel=%s,enabled=%s,version=9,
                        updated_by='fixture-admin',last_error='fixture error',last_attempt_at=now() WHERE id=1""",
                        (selected, enabled),
                    )
                    original = conn.execute(
                        "SELECT * FROM notification_settings"
                    ).fetchone()
                    conn.execute(
                        "UPDATE notification_feishu_settings SET secret_encrypted='fixture-cipher-feishu'"
                    )
                    conn.execute(
                        "UPDATE notification_dingtalk_webhook_settings SET webhook_encrypted='fixture-cipher-webhook'"
                    )
                self.verify(connect)
                with connect() as conn:
                    # Repeat only notification migrations. Later unrelated
                    # versioned migrations are applied once by the ledger.
                    for migration in MIGRATIONS:
                        if migration.name not in {
                            "011_notification_channels_email.sql",
                            "012_wecom_webhook.sql",
                        }:
                            continue
                        conn.execute(migration.read_text())
                    rows = {
                        r["channel"]: r
                        for r in conn.execute("SELECT * FROM notification_settings")
                    }
                    self.assertEqual(
                        set(rows),
                        {"feishu_app", "dingtalk_webhook", "email", "wecom_webhook"},
                    )
                    for key, value in original.items():
                        if key != "id":
                            self.assertEqual(rows[selected][key], value)
                    for name in rows.keys() - {selected}:
                        self.assertFalse(rows[name]["enabled"])
                        self.assertIsNone(rows[name]["last_attempt_at"])
                        self.assertEqual(rows[name]["version"], 1)
                    self.assertEqual(
                        conn.execute(
                            "SELECT secret_encrypted FROM notification_feishu_settings"
                        ).fetchone()["secret_encrypted"],
                        "fixture-cipher-feishu",
                    )
                    self.assertEqual(
                        conn.execute(
                            "SELECT webhook_encrypted FROM notification_dingtalk_webhook_settings"
                        ).fetchone()["webhook_encrypted"],
                        "fixture-cipher-webhook",
                    )

    def test_wecom_upgrade_retains_all_existing_settings_and_repeated_startup(self):
        with isolated_schema() as connect:
            self.apply_prefix(connect, 11)
            with connect() as conn:
                conn.execute(
                    "UPDATE notification_settings SET enabled=true,version=7,last_error='fixture error'"
                )
                conn.execute(
                    "UPDATE notification_email_settings SET smtp_host='smtp.example.test',secret_encrypted='fixture-email-cipher'"
                )
                before = conn.execute(
                    "SELECT * FROM notification_settings ORDER BY channel"
                ).fetchall()
            self.verify(connect)
            with connect() as conn:
                upgraded = conn.execute(
                    "SELECT * FROM notification_settings WHERE channel!='wecom_webhook' ORDER BY channel"
                ).fetchall()
                self.assertEqual(
                    [{k: r[k] for k in before[0]} for r in upgraded], before
                )
                self.assertTrue(all(r["last_delivery_id"] is None for r in upgraded))
                self.assertEqual(
                    conn.execute(
                        "SELECT secret_encrypted FROM notification_email_settings"
                    ).fetchone()["secret_encrypted"],
                    "fixture-email-cipher",
                )
                self.assertFalse(
                    conn.execute(
                        "SELECT enabled FROM notification_settings WHERE channel='wecom_webhook'"
                    ).fetchone()["enabled"]
                )
                conn.execute(
                    "UPDATE notification_wecom_webhook_settings SET webhook_encrypted='fixture-wecom-cipher',mentioned_list='[\"ops_user\"]'"
                )
                conn.execute(
                    "UPDATE notification_settings SET enabled=true,version=3 WHERE channel='wecom_webhook'"
                )
                wecom_migration = next(
                    p for p in MIGRATIONS if p.name == "012_wecom_webhook.sql"
                )
                conn.execute(wecom_migration.read_text())
            self.verify(connect)
            with connect() as conn:
                self.assertEqual(
                    conn.execute(
                        "SELECT webhook_encrypted,mentioned_list FROM notification_wecom_webhook_settings"
                    ).fetchone(),
                    {
                        "webhook_encrypted": "fixture-wecom-cipher",
                        "mentioned_list": ["ops_user"],
                    },
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT version FROM notification_settings WHERE channel='wecom_webhook'"
                    ).fetchone()["version"],
                    3,
                )
