"""Run: .venv/bin/python -m unittest discover -s tests."""

from session_fixture import fixture_identity, session_auth
from database import isolated_schema, DSN
from test_auth import token as dashboard_token
import hashlib
import time

import unittest
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from new_api_cockpit import auth, balance, ledger_money
from new_api_cockpit import timers
from new_api_cockpit.app import app


class BalanceTest(unittest.TestCase):
    def setUp(self):
        self.ledger = self.enterContext(
            patch.object(
                ledger_money,
                "load",
                return_value=ledger_money.LedgerMoney.from_options(
                    {
                        "SystemName": "三生AI网关",
                        "general_setting.quota_display_type": "CNY",
                        "USDExchangeRate": "1",
                    }
                ),
            )
        )

    def test_external_balance_response_shape_and_live_snapshot_after_auth(self):
        snapshot = {
            "configured": True,
            "valid": True,
            "settings": {"budget": Decimal("220000"), "threshold": Decimal("2000")},
            "state": {
                "archived_amount": Decimal("189626.08"),
                "current_amount": Decimal("28416.83"),
                "remaining": Decimal("1957.09"),
                "checked_at": datetime(2026, 9, 16, 23, 34, 46, tzinfo=balance.TZ),
            },
        }
        with (
            patch(
                "new_api_cockpit.app.verify_pat",
                return_value={"id": 1, "username": "test_admin", "role": 100},
            ) as verify,
            patch("new_api_cockpit.balance.snapshot", return_value=snapshot) as load,
            patch("new_api_cockpit.balance.check_once") as check,
        ):
            response = app.test_client().get(
                "/cockpit/api/statistics/balance",
                headers={"Authorization": "Bearer fixture-admin-pat"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "code": 0,
                "data": {
                    "site": "三生AI网关",
                    "currency": "CNY",
                    "total_quota": 220000.0,
                    "used_quota": 218042.91,
                    "remaining_quota": 1957.09,
                    "alert_threshold": 2000.0,
                    "usage_percent": 99.11,
                    "checked_at": "2026-09-16T23:34:46+08:00",
                },
            },
        )
        verify.assert_called_once_with("fixture-admin-pat")
        load.assert_called_once_with(live=True)
        check.assert_not_called()

    @unittest.skipUnless(DSN, "Requires disposable PostgreSQL")
    def test_balance_entry_checks_pat_kind_identity_current_grants_and_expiry(self):
        # No real credentials. Exercise the Flask gate, SQL read and permission
        # mapping. Only New API's identity response and the balance are fixtures.
        db = self.enterContext(isolated_schema())
        pat = "nap_balance_reader_fixture"
        with db() as conn:
            conn.execute("""CREATE TABLE test_grants(token_hash text,user_id int,scopes text,expires_at bigint);
                CREATE VIEW user_access_tokens AS SELECT * FROM test_grants""")
            conn.execute(
                "INSERT INTO test_grants VALUES(%s,12,%s,0)",
                (
                    hashlib.sha256(pat.encode()).hexdigest(),
                    '["log:read","channel:read"]',
                ),
            )
        client = app.test_client()
        client.set_cookie(auth.COOKIE_NAME, dashboard_token(), path=auth.COOKIE_PATH)

        def get(bearer):
            return client.get(
                "/cockpit/api/statistics/balance",
                headers={"Authorization": "Bearer " + bearer} if bearer else {},
            )

        active = {"id": 12, "username": "fixture", "role": 10, "status": 1}
        reply = dict(
            configured=True,
            valid=True,
            settings=dict(budget=Decimal(20), threshold=Decimal(2)),
            state=dict(
                archived_amount=Decimal(4),
                current_amount=Decimal(3),
                remaining=Decimal(13),
                checked_at=datetime(2026, 9, 16, tzinfo=balance.TZ),
            ),
        )
        with (
            patch.object(auth.psycopg, "connect", db),
            patch.object(auth.account, "read", return_value=active) as verify,
            patch.object(balance, "snapshot", return_value=reply) as snapshot,
        ):
            for wrong in (
                None,
                "sk-test-model-only",
                dashboard_token(),
                dashboard_token(exp=1),
            ):
                self.assertEqual(get(wrong).status_code, 401)
            verify.assert_not_called()
            snapshot.assert_not_called()
            success = get(pat)
            self.assertEqual(success.status_code, 200)
            self.assertEqual(success.json["data"]["remaining_quota"], 13)
            verify.assert_called_once_with("/api/user/self", pat)
            snapshot.assert_called_once_with(live=True)
            self.assertNotIn(pat, success.text)
            snapshot.reset_mock()
            verify.return_value = {**active, "id": 13}
            self.assertEqual(get(pat).status_code, 401)
            verify.return_value = {**active, "role": 1}
            self.assertEqual(get(pat).status_code, 403)
            verify.return_value = active
            with db() as conn:
                conn.execute("UPDATE test_grants SET scopes=%s", ('["log:read"]',))
            self.assertEqual(get(pat).status_code, 403)
            with db() as conn:
                conn.execute(
                    "UPDATE test_grants SET scopes=%s,expires_at=%s",
                    ('["log:read","channel:read"]', int(time.time()) - 1),
                )
            self.assertEqual(get(pat).status_code, 401)
            with db() as conn:
                conn.execute("DELETE FROM test_grants")
            self.assertEqual(get(pat).status_code, 401)
            snapshot.assert_not_called()

    def test_external_balance_api_rejects_basic_and_unavailable_data(self):
        client = app.test_client()
        with patch(
            "new_api_cockpit.app.request_identity", side_effect=fixture_identity
        ):
            response = client.get(
                "/cockpit/api/statistics/balance", auth=("test_admin", "fixture")
            )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        with (
            patch(
                "new_api_cockpit.app.verify_pat",
                return_value={"id": 1, "username": "test_admin", "role": 100},
            ),
            patch(
                "new_api_cockpit.balance.snapshot",
                return_value={"configured": True, "valid": False},
            ),
        ):
            response = client.get(
                "/cockpit/api/statistics/balance",
                headers={"Authorization": "Bearer fixture"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["code"], 503)

    def test_replay_one_quota_total_under_each_site_quote_without_repricing(self):
        raw = ledger_money.stored_quota(500002000)
        self.assertEqual(raw, Decimal("1000.004"))
        snapshot = dict(
            configured=True,
            valid=True,
            settings=dict(budget=Decimal("1250"), threshold=Decimal("300")),
            state=dict(
                archived_amount=Decimal("990.004"),
                current_amount=Decimal("10"),
                remaining=Decimal("1250") - raw,
                checked_at=datetime.now(balance.TZ),
            ),
            alerts=[],
            months=[dict(amount=Decimal("990.004"))],
        )
        client = app.test_client()
        for default, rate, unit, expected in [
            ("CNY", "1", "500000", "1000.004"),
            ("CNY", "6.8", "500000", "6800.0272"),
            ("USD", "6.8", "1000000", "500.002"),
            ("CNY", "6.8", "1000000", "3400.0136"),
        ]:
            self.ledger.return_value = ledger_money.LedgerMoney.from_options(
                {
                    "general_setting.quota_display_type": default,
                    "QuotaPerUnit": unit,
                    "USDExchangeRate": rate,
                }
            )
            with (
                self.subTest(default=default, rate=rate, unit=unit),
                patch(
                    "new_api_cockpit.app.verify_pat",
                    return_value={"id": 1, "username": "fixture", "role": 100},
                ),
                patch.object(balance, "snapshot", return_value=snapshot),
            ):
                res = client.get(
                    "/cockpit/api/statistics/balance",
                    headers={"Authorization": "Bearer fixture"},
                )
                self.assertEqual(res.status_code, 200)
                data = res.json["data"]
                self.assertEqual(data["currency"], default)
                self.assertEqual(Decimal(str(data["used_quota"])), Decimal(expected))
                self.assertEqual(data["usage_percent"], 80.00)
                view = ledger_money.status(snapshot)
                self.assertEqual(
                    view["state"]["amounts"][default]["spent"], Decimal(expected)
                )
                self.assertEqual(
                    view["settings"]["amounts"][default]["budget"] - Decimal(expected),
                    view["state"]["amounts"][default]["remaining"],
                )
                self.assertEqual(snapshot["months"], [dict(amount=Decimal("990.004"))])

    def test_budget_writes_use_both_original_currencies_and_fail_closed_on_stale_quote(
        self,
    ):
        options = {"QuotaPerUnit": "1000000", "USDExchangeRate": "6.8"}
        ledger = ledger_money.LedgerMoney.from_options(options)
        self.ledger.return_value = ledger
        body = self.body(
            quote=ledger.site.quote(),
            budget={"amount": "100.01", "currency": "CNY"},
            threshold={"amount": "5.01", "currency": "USD"},
        )
        values = balance.validate_settings(body)
        self.assertEqual(values["budget"], Decimal("29.414706"))
        self.assertEqual(values["threshold"], Decimal("10.02"))
        self.ledger.assert_called_once_with()
        with self.assertRaises(ledger_money.QuoteChanged):
            balance.validate_settings(
                dict(body, quote={"quota_per_unit": "500000", "usd_cny_rate": "6.8"})
            )
        with self.assertRaises(ledger_money.QuoteChanged):
            balance.validate_settings(
                dict(body, quote={"quota_per_unit": "1000000", "usd_cny_rate": "7"})
            )
        for invalid in [
            dict(budget="100"),
            dict(threshold={"amount": "10", "currency": "GBP"}),
            dict(quote=None),
            dict(budget={"amount": "", "currency": "USD"}),
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                balance.validate_settings({**body, **invalid})
        self.ledger.return_value = ledger_money.LedgerMoney.from_options(
            {
                **options,
                "general_setting.quota_display_type": "CNY",
                "USDExchangeRate": "0",
            }
        )
        self.assertEqual(self.ledger.return_value.currency, "USD")
        with self.assertRaises(ValueError):
            balance.validate_settings(body)
        self.assertEqual(
            balance.validate_settings(dict(body, budget=None))["threshold"],
            Decimal("10.02"),
        )

    def test_balance_recalculates_each_time_without_alert_side_effects(self):
        fixture = {
            "configured": True,
            "valid": True,
            "settings": {"budget": Decimal(0), "threshold": Decimal(10)},
            "state": {
                "archived_amount": Decimal(1),
                "current_amount": Decimal(2),
                "remaining": Decimal(-3),
                "checked_at": datetime(2026, 9, 19, tzinfo=balance.TZ),
            },
        }
        with (
            patch(
                "new_api_cockpit.app.verify_pat",
                return_value={"id": 1, "username": "test_admin", "role": 100},
            ),
            patch("new_api_cockpit.balance.snapshot", return_value=fixture) as load,
            patch("new_api_cockpit.balance.check_once") as check,
            patch("new_api_cockpit.notifications.notify_safely") as notify,
        ):
            for _ in range(2):
                response = app.test_client().get(
                    "/cockpit/api/statistics/balance",
                    headers={"Authorization": "Bearer fixture"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.json["data"]["usage_percent"])
                self.assertEqual(response.json["data"]["remaining_quota"], -3)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(load.call_count, 2)
            check.assert_not_called()
            notify.assert_not_called()

    def test_next_run_at_ten(self):
        before = datetime(2026, 9, 16, 9, 59, tzinfo=balance.TZ)
        self.assertEqual(
            timers.next_balance_run(before), before.replace(hour=10, minute=0)
        )
        after = datetime(2026, 9, 16, 22, 30, tzinfo=balance.TZ)
        self.assertEqual(
            timers.next_balance_run(after), datetime(2026, 9, 17, 10, tzinfo=balance.TZ)
        )

    def test_changed_rate_rejects_write_before_touching_monitor_database(self):
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch.object(balance, "connect") as monitor,
        ):
            res = app.test_client().put(
                "/cockpit/api/statistics/balance/settings",
                auth=session_auth("test_admin"),
                headers={"X-Statistics-Request": "1"},
                json=self.body(
                    quote=dict(quota_per_unit="500000", usd_cny_rate="6.8"),
                    budget=dict(amount="680", currency="CNY"),
                    threshold=None,
                ),
            )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.json["code"], "BALANCE_QUOTE_CHANGED")
        monitor.assert_not_called()

    def test_manual_check_endpoint(self):
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch("new_api_cockpit.balance.check_once", return_value=True) as check,
            patch(
                "new_api_cockpit.balance.snapshot",
                return_value={
                    "configured": True,
                    "settings": {"budget": 45, "threshold": 7},
                    "state": None,
                    "alerts": [],
                    "months": [],
                },
            ) as snapshot,
        ):
            client = app.test_client()
            url = "/cockpit/api/statistics/balance/check"
            self.assertEqual(
                client.post(url, json={}, auth=session_auth("test_admin")).status_code,
                403,
            )
            check.assert_not_called()
            response = client.post(
                url,
                json={},
                auth=session_auth("test_admin"),
                headers={"X-Statistics-Request": "1"},
            )
            self.assertEqual(response.status_code, 200)
            check.assert_called_once_with(daily=False)
            snapshot.assert_called_once_with(live=False)
            check.side_effect = balance.CheckBusy()
            self.assertEqual(
                client.post(
                    url,
                    json={},
                    auth=session_auth("test_admin"),
                    headers={"X-Statistics-Request": "1"},
                ).status_code,
                409,
            )

    def body(self, **values):
        return dict(
            dict(
                budget="100.00",
                threshold="10",
                start_month="2026-01",
                enabled=True,
                version=1,
            ),
            **values,
        )

    def test_validation(self):
        result = balance.validate_settings(self.body(), date(2026, 2, 10))
        self.assertEqual(result["budget"], Decimal(100))
        self.assertEqual(result["start_month"], date(2026, 1, 1))
        for changes in [
            dict(budget="NaN"),
            dict(threshold="Infinity"),
            dict(budget="-1"),
            dict(budget="1.001"),
            dict(enabled="true"),
            dict(version=True),
            dict(start_month="2026-03"),
            dict(start_month="2026-1"),
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                balance.validate_settings(self.body(**changes), date(2026, 2, 10))

    def test_usage_channels_endpoint(self):
        rows = [
            {
                "channel_id": 1,
                "channel_name": "主渠道",
                "channel_status": 1,
            }
        ]
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch(
                "new_api_cockpit.balance.usage_channels_snapshot",
                return_value=rows,
            ),
        ):
            response = app.test_client().get(
                "/cockpit/api/statistics/balance/usage-channels",
                auth=session_auth("test_admin"),
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"rows": rows})

    def test_recalculate_history_endpoints(self):
        client = app.test_client()
        body = self.body()
        preview_rows = [{"month": "2026-01", "before": "10", "after": "12"}]
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch(
                "new_api_cockpit.balance.history_preview",
                return_value={"version": 1, "rows": preview_rows},
            ) as preview,
            patch(
                "new_api_cockpit.balance.recalculate_history",
                return_value={"version": 2, "months": 1},
            ) as recalculate,
        ):
            preview_url = "/cockpit/api/statistics/balance/recalculate-history/preview"
            apply_url = "/cockpit/api/statistics/balance/recalculate-history"
            self.assertEqual(
                client.post(
                    preview_url, json=body, auth=session_auth("test_admin")
                ).status_code,
                403,
            )
            response = client.post(
                preview_url,
                json=body,
                auth=session_auth("test_admin"),
                headers={"X-Statistics-Request": "1"},
            )
            self.assertEqual(response.get_json()["rows"], preview_rows)
            preview.assert_called_once_with(body, operator_id=1)
            payload = {"settings": body, "preview": preview_rows}
            response = client.post(
                apply_url,
                json=payload,
                auth=session_auth("test_admin"),
                headers={"X-Statistics-Request": "1"},
            )
            self.assertEqual(response.status_code, 409)
            recalculate.assert_not_called()

    def test_month_boundaries(self):
        self.assertEqual(
            balance.month_list(date(2025, 12, 1), date(2026, 3, 1)),
            [date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)],
        )

    def test_api_writes_require_auth_and_custom_header(self):
        client = app.test_client()
        with patch("new_api_cockpit.app.request_identity", return_value=None):
            self.assertEqual(
                client.put(
                    "/cockpit/api/statistics/balance/settings", json=self.body()
                ).status_code,
                401,
            )
        with (
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity),
            patch("new_api_cockpit.balance.save_settings") as save,
        ):
            args = dict(auth=session_auth("test_admin"), json=self.body())
            self.assertEqual(
                client.put(
                    "/cockpit/api/statistics/balance/settings", **args
                ).status_code,
                403,
            )
            self.assertEqual(
                client.put(
                    "/cockpit/api/statistics/balance/settings",
                    headers={
                        "X-Statistics-Request": "1",
                        "Sec-Fetch-Site": "cross-site",
                    },
                    **args,
                ).status_code,
                403,
            )
            save.assert_not_called()
            self.assertEqual(
                client.put(
                    "/cockpit/api/statistics/balance/settings",
                    headers={"X-Statistics-Request": "1"},
                    **args,
                ).status_code,
                200,
            )
            save.assert_called_once_with(self.body(), "test_admin")
            save.side_effect = balance.SettingsConflict()
            self.assertEqual(
                client.put(
                    "/cockpit/api/statistics/balance/settings",
                    headers={"X-Statistics-Request": "1"},
                    **args,
                ).status_code,
                409,
            )

    def test_unconfigured(self):
        with patch.dict("os.environ", {"MONITOR_DATABASE_URL": ""}):
            self.assertEqual(balance.snapshot(), {"configured": False})


if __name__ == "__main__":
    unittest.main()
