"""Two ledgers, shared archives, mocked read-only source; real PostgreSQL locks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from database import MonitorTestCase
from session_fixture import session_auth, fixture_identity
from new_api_cockpit import balance, ledger_money, scopes
from new_api_cockpit.app import app


class HistoryReviewTest(MonitorTestCase):
    def setUp(self):
        super().setUp()
        self.now = datetime.now(balance.TZ).replace(day=12, hour=11)
        self.month = (self.now.date().replace(day=1) - timedelta(days=1)).replace(day=1)
        self.catalog[0].update(tag_value="red")
        self.catalog.append(
            dict(
                channel_id=2, channel_name="second", tag_value="blue", channel_status=2
            )
        )
        scopes.refresh_scopes()
        self.source = [45, 50]
        self.ledger = self.enterContext(
            patch.object(
                ledger_money,
                "load",
                return_value=ledger_money.LedgerMoney.from_options(
                    {"USDExchangeRate": "7.3"}
                ),
            )
        )
        self.read = self.enterContext(
            patch.object(balance, "source_channel_amounts", side_effect=self.amounts)
        )
        self.body = dict(
            start_month=self.month.strftime("%Y-%m"),
            enabled=True,
            budget="115",
            threshold="10",
            version=1,
        )
        balance.save_settings(self.body, "operator")
        self.body["version"] = 2
        self.source = [50, 60]
        with self.connect() as conn:
            self.scope = {
                r["tag_value"]: r["id"]
                for r in conn.execute("SELECT * FROM balance_scopes WHERE kind='tag'")
            }

    def amounts(self, months, now):
        return {
            m: [
                dict(channel_id=i, channel_name="old", amount=Decimal(n))
                for i, n in enumerate(self.source, 1)
            ]
            if m == self.month
            else []
            for m in months
        }

    def preview(self):
        return balance.history_preview(self.body, self.now, operator_id=1)

    def apply(self, ticket, **extra):
        return balance.recalculate_history(
            self.body,
            ticket,
            "operator",
            **dict(dict(now=self.now, operator_id=1), **extra),
        )

    def archive(self):
        with self.connect() as conn:
            return [
                tuple(r.values())
                for r in conn.execute(
                    "SELECT channel_id,amount,archived_at FROM balance_month_channels ORDER BY channel_id"
                )
            ], conn.execute(
                "SELECT count(*) AS n FROM balance_history_revisions"
            ).fetchone()["n"]

    def test_other_ledger_and_equal_totals_conflict_without_side_effects(self):
        initial = self.archive()
        preview = balance.history_preview(
            dict(self.body, version=1), self.now, self.scope["red"], operator_id=1
        )
        self.assertEqual(
            {r["scope_name"] for r in preview["ledgers"]}, {"全部", "red", "blue"}
        )
        self.assertEqual([r["channel_id"] for r in preview["channels"]], [1, 2])
        self.assertEqual(self.archive(), initial)
        self.source = [50, 80]
        with self.assertRaises(balance.HistoryPreviewChanged):
            balance.recalculate_history(
                dict(self.body, version=1),
                preview["review_token"],
                "operator",
                self.now,
                self.scope["red"],
                operator_id=1,
            )
        self.source = [50, 60]
        token = self.preview()["review_token"]
        self.source = [52, 58]
        with self.assertRaises(balance.HistoryPreviewChanged):
            self.apply(token)
        self.assertEqual(self.archive(), initial)

    def test_binding_expiry_configuration_and_missing_source(self):
        initial = self.archive()
        token = self.preview()["review_token"]
        for change in (dict(operator_id=2), dict(now=self.now + timedelta(minutes=15))):
            with self.assertRaises(balance.HistoryPreviewChanged):
                self.apply(token, **change)
        with self.assertRaises(balance.HistoryPreviewChanged):
            self.apply(token + "0")
        self.catalog[0]["tag_value"] = "blue"
        with self.assertRaises(balance.HistoryPreviewChanged):
            self.apply(token)
        self.catalog[0]["tag_value"] = "red"
        with self.connect() as conn:
            conn.execute(
                "UPDATE balance_settings SET version=version+1 WHERE scope_id=%s",
                (self.scope["blue"],),
            )
        with self.assertRaises(balance.HistoryPreviewChanged):
            self.apply(token)
        for self.source in ([110], [44, 100], [45, 50]):
            self.assertNotIn("review_token", self.preview())
        self.assertEqual(initial, self.archive())

    def test_concurrent_confirm_updates_only_archives_and_local_alert_once(self):
        token = self.preview()["review_token"]
        self.read.reset_mock()

        def attempt():
            try:
                return self.apply(token)["months"]
            except balance.HistoryPreviewChanged:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(
                [f.result() for f in [pool.submit(attempt), pool.submit(attempt)]],
                [1, "conflict"],
            )
        self.assertEqual(self.read.call_count, 2)
        with self.connect() as conn:
            self.assertEqual(
                conn.execute("SELECT amount FROM balance_months").fetchone()["amount"],
                110,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT remaining FROM balance_alerts WHERE scope_id=1"
                ).fetchone()["remaining"],
                5,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT version FROM balance_settings WHERE scope_id=1"
                ).fetchone()["version"],
                2,
            )
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM balance_daily_runs").fetchone()[
                    "n"
                ],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) AS n FROM balance_history_revisions"
                ).fetchone()["n"],
                1,
            )
        self.notify.assert_not_called()

    def test_endpoint_sealed_payload_and_stale_confirmation(self):
        url = "/cockpit/api/statistics/balance/recalculate-history"
        kwargs = dict(
            headers={"X-Statistics-Request": "1"}, auth=session_auth("operator")
        )
        with patch(
            "new_api_cockpit.app.request_identity", side_effect=fixture_identity
        ):
            client = app.test_client()
            result = client.post(url + "/preview", json=self.body, **kwargs)
            self.assertEqual(result.status_code, 200)
            payload = {
                "review_token": result.json["review_token"],
                "settings": self.body,
            }
            self.assertEqual(
                client.post(url, json=payload, auth=kwargs["auth"]).status_code, 403
            )
            self.assertEqual(client.post(url, json=payload, **kwargs).status_code, 200)
            self.assertEqual(client.post(url, json=payload, **kwargs).status_code, 409)

    def test_rollback_includes_channels_audit_and_state(self):
        token = self.preview()["review_token"]
        initial = self.archive()
        with patch.object(
            balance, "persist_state", side_effect=RuntimeError("fixture")
        ):
            with self.assertRaises(RuntimeError):
                self.apply(token)
        self.assertEqual(initial, self.archive())
