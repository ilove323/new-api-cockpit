"""Disposable source and monitor schemas, simulated external writes only."""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest import TestCase, skipUnless
from unittest.mock import patch

from database import DSN, isolated_schema
from session_fixture import fixture_identity, session_auth
from new_api_cockpit import (
    balance,
    currency_display,
    ledger_money,
    operation_records as records,
    quota,
    quota_schedule as schedules,
    quota_schedule_executor as executor,
    user_management as keys,
)
from new_api_cockpit.app import app
from new_api_cockpit.report import TZ


@skipUnless(DSN, "Requires a disposable PostgreSQL database")
class CurrencyActionsTest(TestCase):
    def setUp(self):
        self.source = self.enterContext(isolated_schema())
        self.monitor = self.enterContext(isolated_schema())
        self.enterContext(patch.object(quota, "connect", self.source))
        self.enterContext(patch.object(balance, "connect", self.monitor))
        self.enterContext(patch.object(balance, "configured", return_value=True))
        self.enterContext(
            patch.object(quota.user_pat, "configured", return_value=False)
        )
        self.enterContext(
            patch("new_api_cockpit.app.request_identity", side_effect=fixture_identity)
        )
        self.send = self.enterContext(patch.object(quota, "_call_manage"))
        self.key_send = self.enterContext(patch.object(keys, "call_api"))
        balance.initialize()
        with self.source() as c:
            c.execute("""CREATE TABLE users(id bigint PRIMARY KEY,username text,display_name text,
                "group" text,role integer,status integer,quota bigint,used_quota bigint DEFAULT 0,
                remark text DEFAULT '',access_token text,deleted_at timestamptz);
                CREATE TABLE tokens(id bigint PRIMARY KEY,user_id bigint,key text,name text,status integer,
                created_time bigint DEFAULT 0,accessed_time bigint DEFAULT 0,expired_time bigint DEFAULT -1,
                remain_quota bigint,used_quota bigint,unlimited_quota boolean DEFAULT false,
                model_limits_enabled boolean DEFAULT false,model_limits text DEFAULT '',allow_ips text DEFAULT '',
                "group" text,cross_group_retry boolean DEFAULT false,auto_groups text DEFAULT '',deleted_at timestamptz);
                CREATE TABLE options(key text PRIMARY KEY,value text);
                INSERT INTO options VALUES ('QuotaPerUnit','500000'),('USDExchangeRate','7.3'),
                 ('general_setting.quota_display_type','CNY'),('Price','3');
                INSERT INTO users(id,username,"group",role,status,quota,access_token)
                 VALUES(1,'admin','admins',100,1,0,'fixture-only');
                INSERT INTO users(id,username,"group",role,status,quota)
                 SELECT n,'user-'||n,'dev',1,1,50000000 FROM generate_series(2,7) n;
                INSERT INTO tokens(id,user_id,key,name,status,remain_quota,used_quota,"group")
                 VALUES(10,2,'example-only','example',1,5000000,3000,'dev');""")
        self.now = datetime(2026, 10, 2, tzinfo=TZ)
        self.request = dict(user_ids=[2], mode="add", currency="CNY", amount="100")
        self.rule = dict(
            enabled=True,
            period="daily",
            operation="add",
            currency="CNY",
            amount="730",
            groups=["dev"],
        )

    def option(self, key, value):
        with self.source() as c:
            c.execute("UPDATE options SET value=%s WHERE key=%s", (value, key))

    def post(self, body, phase):
        return app.test_client().post(
            "/cockpit/api/users/quota/" + phase,
            json=body,
            auth=session_auth("admin"),
            headers={"X-Quota-Action": "preview" if phase == "preview" else "confirm"},
        )

    def test_manual_delta_survives_concurrent_usage_and_preserves_operation_quote(self):
        preview = self.post(self.request, "preview").json
        self.assertEqual(preview["amount_units"], 6849315)
        self.assertEqual(preview["users"][0]["before"], "730.0")
        self.send.assert_not_called()
        with self.source() as c:
            c.execute("UPDATE users SET quota=quota-1000000 WHERE id=2")
        body = {**self.request, "quote": preview["quote"]}
        result = self.post(body, "apply")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.send.call_args.args[1:], (2, "add", 6849315))
        for change in (
            {"mode": "subtract"},
            {"user_ids": [3]},
            {"amount": "101"},
            {"currency": "USD"},
        ):
            self.assertEqual(self.post({**body, **change}, "apply").status_code, 409)
        self.assertEqual(self.send.call_count, 1)
        subtract = {**self.request, "mode": "subtract"}
        subtract["quote"] = self.post(subtract, "preview").json["quote"]
        self.assertEqual(self.post(subtract, "apply").status_code, 200)
        self.assertEqual(self.send.call_args.args[1:], (2, "subtract", 6849315))
        self.option("USDExchangeRate", "7.1")
        row = next(
            r
            for r in records.list_records("admin", {})["rows"]
            if r["id"] == result.json["operation_id"]
        )
        self.assertEqual(row["parameters"]["quote"]["usd_cny_rate"], "7.3")
        detail = records.detail("admin", "management", row["id"])
        self.assertEqual(detail["rows"][0]["before_data"]["quota"], 49000000)
        self.assertEqual(
            detail["quote"], {"quota_per_unit": "500000", "usd_cny_rate": "7.3"}
        )

    def test_browser_wave_check_is_bound_to_its_recipients_and_not_the_operator_balance(
        self,
    ):
        body = {**self.request, "user_ids": list(range(2, 8))}
        preview = self.post(body, "preview").json
        first, last = preview["wave_checks"]
        wave = {**body, "user_ids": [7], "quote": {**preview["quote"], "check": first}}
        self.assertEqual(self.post(wave, "apply").status_code, 409)
        self.send.assert_not_called()
        self.option("USDExchangeRate", "7.30")
        self.assertEqual(
            self.post({**wave, "user_ids": body["user_ids"][:5]}, "apply").status_code,
            200,
        )
        wave["quote"]["check"] = last
        self.assertEqual(self.post(wave, "apply").status_code, 200)
        self.assertEqual(
            sorted(c.args[1] for c in self.send.call_args_list), body["user_ids"]
        )

    def test_new_requests_cannot_skip_revalidation_or_mix_legacy_units(self):
        self.assertEqual(self.post(self.request, "apply").status_code, 400)
        for fields in (
            {"amount_yuan": "2"},
            {"currency": None},
            {"amount": "NaN"},
            {"amount": "0.0000001"},
        ):
            self.assertEqual(
                self.post({**self.request, **fields}, "preview").status_code, 400
            )
        quote = self.post(self.request, "preview").json["quote"]
        self.option("USDExchangeRate", "7.1")
        result = self.post({**self.request, "quote": quote}, "apply")
        self.assertEqual(
            (result.status_code, result.json["code"]), (409, "QUOTA_QUOTE_CHANGED")
        )
        self.option("QuotaPerUnit", "1000000")
        self.assertEqual(
            self.post(
                {**self.request, "currency": "USD", "quote": quote}, "apply"
            ).status_code,
            409,
        )
        self.send.assert_not_called()
        self.assertEqual(records.list_records("admin", {})["rows"], [])
        self.option("USDExchangeRate", "0")
        self.assertEqual(self.post(self.request, "preview").status_code, 400)
        usd = {**self.request, "currency": "USD"}
        preview = self.post(usd, "preview").json
        self.assertEqual(
            self.post({**usd, "quote": preview["quote"]}, "apply").status_code, 200
        )
        self.assertEqual(self.send.call_args.args[1:], (2, "add", 100000000))
        legacy = dict(user_ids=[2], mode="add", amount_yuan="100")
        self.assertEqual(self.post(legacy, "apply").status_code, 200)
        self.assertEqual(self.send.call_args.args[1:], (2, "add", 50000000))

    def test_direct_multi_wave_apply_stops_without_sending_stale_second_wave(self):
        body = {**self.request, "user_ids": list(range(2, 8))}
        preview = self.post(body, "preview").json
        self.assertEqual(preview["total_amount"], "600")
        finish = records.finish_quota

        def after_first(*args, **kwargs):
            finish(*args, **kwargs)
            if not kwargs.get("final"):
                self.option("USDExchangeRate", "7")

        with patch.object(records, "finish_quota", side_effect=after_first):
            result = self.post({**body, "quote": preview["quote"]}, "apply").json
        self.assertFalse(result["completed"])
        self.assertEqual(result["remaining_user_ids"], [7])
        self.assertEqual(self.send.call_count, 5)
        self.assertEqual(
            records.list_records("admin", {})["rows"][0]["state"], "partial"
        )
        entries = records.detail("admin", "management", result["operation_id"])
        self.assertEqual([r["user_id"] for r in entries["rows"]], [2, 3, 4, 5, 6])

    def test_same_quota_on_user_key_manual_preview_and_ledger_after_site_changes(self):
        with self.source() as conn:
            conn.execute("UPDATE users SET quota=350000 WHERE id=2")
            conn.execute("UPDATE tokens SET remain_quota=350000 WHERE id=10")

        def own_list(path, credential, user_id):
            self.assertEqual(path, "/api/token/?p=1&page_size=100")
            self.assertEqual(user_id, 2)
            with self.source() as conn:
                token = conn.execute(
                    "SELECT id,user_id,remain_quota,unlimited_quota,status,expired_time,name FROM tokens WHERE user_id=%s",
                    (user_id,),
                ).fetchone()
            return {"data": {"items": [token], "total": 1}}

        for unit, rate, usd, cny in [
            ("500000", "1", "0.7", "0.7"),
            ("1000000", "7.3", "0.35", "2.555"),
            ("1000000", "6.8", "0.35", "2.38"),
            ("1000000", "0", "0.35", None),
        ]:
            self.option("QuotaPerUnit", unit)
            self.option("USDExchangeRate", rate)
            users = quota.list_users()
            user = next(row for row in users["rows"] if row["id"] == 2)
            tokens = keys.list_grouped("admin", {})
            with (
                patch(
                    "new_api_cockpit.app.request_identity",
                    side_effect=lambda: {**fixture_identity(), "id": 2, "role": 1},
                ),
                patch("new_api_cockpit.manual.upstream", side_effect=own_list),
            ):
                manual = (
                    app.test_client()
                    .get("/cockpit/api/manual/tokens", auth=session_auth("user-2"))
                    .json
                )
            preview = self.post({**self.request, "currency": "USD"}, "preview").json
            with patch.object(ledger_money.psycopg, "connect", self.source):
                ledger = ledger_money.load()
            amounts = ledger.view(
                {"amount": ledger_money.stored_quota(350000)}, "amount"
            )["amounts"]
            for item in (users, tokens, manual):
                actual = item["currency_display"]["usd_cny_rate"]
                if cny is None:
                    self.assertIsNone(actual)
                else:
                    self.assertEqual(Decimal(actual), Decimal(rate))
            for value in (
                user["quota_usd"],
                tokens["rows"][0]["tokens"][0]["remain_quota_usd"],
                manual["tokens"][0]["remain_quota_usd"],
                preview["users"][0]["before"],
                amounts["USD"]["amount"],
            ):
                self.assertEqual(Decimal(value), Decimal(usd))
            if cny:
                self.assertEqual(
                    Decimal(preview["users"][0]["equivalent_before"]), Decimal(cny)
                )
                self.assertEqual(amounts["CNY"]["amount"], Decimal(cny))
            else:
                self.assertIsNone(preview["users"][0]["equivalent_before"])
                self.assertNotIn("CNY", amounts)
        self.send.assert_not_called()
        self.key_send.assert_not_called()

    def test_key_uses_latest_remaining_value_and_never_credits_account(self):
        self.option("QuotaPerUnit", "1000000")
        data = keys.list_grouped("admin", {})
        token = data["rows"][0]["tokens"][0]
        self.assertEqual(
            (token["remain_quota_usd"], token["used_quota_usd"]), ("5", "0.003")
        )

        def request(action, changes):
            return keys.single_action(
                "admin",
                "token",
                2 if action == "create" else 10,
                {"action": action, "changes": changes},
            )

        def upstream(actor, owner, path, **kwargs):
            self.assertEqual(owner, 2)
            if kwargs.get("method") in ("POST", "PUT"):
                return None
            return dict(
                id=10,
                remain_quota=4800000,
                unlimited_quota=False,
                name="example",
                expired_time=-1,
            )

        self.key_send.side_effect = upstream
        quote = {"quota_per_unit": "1000000", "usd_cny_rate": "7.3"}
        price = {"amount": "7.3", "currency": "CNY", "quote": quote}
        request("create", dict(name="finite", **price))
        self.assertEqual(
            self.key_send.call_args.kwargs["body"]["remain_quota"], 1000000
        )
        for mode, expected in [
            ("set", 1000000),
            ("add", 5800000),
            ("subtract", 3800000),
        ]:
            result = request("quota", dict(mode=mode, **price))
            sent = self.key_send.call_args.kwargs["body"]
            self.assertEqual(sent["remain_quota"], expected)
            self.assertFalse(
                {"currency", "amount", "quote", "amount_units", "amount_yuan"}
                & sent.keys()
            )
            detail = records.detail("admin", "management", result["operation_id"])
            self.assertEqual(detail["quote"], quote)
        request("quota", dict(mode="set", amount="0", currency="USD"))
        self.assertEqual(self.key_send.call_args.kwargs["body"]["remain_quota"], 0)
        request("quota", dict(mode="unlimited"))
        self.assertTrue(self.key_send.call_args.kwargs["body"]["unlimited_quota"])
        self.key_send.reset_mock()
        self.option("USDExchangeRate", "7.2")
        with self.assertRaises(keys.Conflict):
            request("quota", dict(mode="add", **price))
        self.key_send.assert_not_called()
        self.send.assert_not_called()

    def execute_at(self, when, run_id=None):
        if run_id is None:
            run_id = schedules.claim_due(when)[0]
        with patch.object(executor, "datetime") as clock:
            clock.now.return_value = when
            executor.execute(run_id, lambda: None)

    def test_rule_prices_once_per_occurrence_not_at_save_or_per_user(self):
        with self.source() as conn:
            conn.execute("""INSERT INTO users(id,username,"group",role,status,quota)
                SELECT n,'user-'||n,'dev',1,1,0 FROM generate_series(8,13) n""")
        rid = schedules.save_rule(
            "admin", self.rule, now=self.now - timedelta(hours=1)
        )["id"]
        self.assertEqual(schedules.list_rules("admin")["rows"][0]["amount"], "730")
        run_id = schedules.claim_due(self.now)[0]
        self.option("USDExchangeRate", "7.1")

        def change_rate(admin, user_id, mode, units):
            if user_id == 2:
                self.option("USDExchangeRate", "8")

        self.send.side_effect = change_rate
        with patch.object(
            currency_display, "read_site", wraps=currency_display.read_site
        ) as read:
            self.execute_at(self.now, run_id)
            self.assertEqual(read.call_count, 1)
        self.assertEqual(self.send.call_count, 12)
        self.send.side_effect = None
        self.assertEqual({c.args[3] for c in self.send.call_args_list}, {51408451})
        self.option("USDExchangeRate", "7.3")
        self.option("QuotaPerUnit", "1000000")
        self.send.reset_mock()
        self.execute_at(self.now + timedelta(days=1))
        self.assertEqual({c.args[3] for c in self.send.call_args_list}, {100000000})
        item = records.detail("admin", "schedule", run_id)
        self.assertEqual(item["quote"]["usd_cny_rate"], "7.1")
        self.assertEqual(item["rows"][0]["after_data"]["amount_units"], 51408451)
        self.option("USDExchangeRate", "0")
        self.send.reset_mock()
        self.execute_at(self.now + timedelta(days=2))
        self.send.assert_not_called()
        schedules.set_enabled("admin", rid, {"version": 1, "enabled": False})
        self.assertFalse(schedules.list_rules("admin")["rows"][0]["enabled"])

    def test_usd_schedule_survives_disabled_rate_and_enable_edit(self):
        self.option("USDExchangeRate", "0")
        rid = schedules.save_rule(
            "admin", {**self.rule, "currency": "USD", "amount": "100", "enabled": False}
        )["id"]
        schedules.set_enabled("admin", rid, {"version": 1, "enabled": True})
        rule = schedules.list_rules("admin")["rows"][0]
        self.assertEqual((rule["amount"], rule["currency"]), ("100", "USD"))
        self.option("QuotaPerUnit", "900000")
        self.execute_at(rule["next_run_at"])
        self.assertEqual({c.args[3] for c in self.send.call_args_list}, {90000000})

    def test_pre_currency_schedule_issues_its_original_rmb_at_run_time(self):
        with self.monitor() as c:
            # Model the deployed 015 trial before the one-time RMB migration.
            c.execute(
                "DELETE FROM schema_migrations WHERE version='016_legacy_cny.sql'"
            )
            c.execute(
                """INSERT INTO quota_schedule_rules(enabled,period,operation,amount_units,
                executor_user_id,executor_username,created_by_user_id,next_run_at,updated_at)
                VALUES(true,'daily','add',50000000,1,'admin',1,%s,now()-interval '1 day')""",
                (self.now,),
            )
            c.execute("INSERT INTO quota_schedule_rule_groups VALUES(1,'dev')")
        balance.initialize()
        self.send.assert_not_called()
        rule = schedules.list_rules("admin")["rows"][0]
        self.assertEqual(
            (rule["currency"], Decimal(rule["amount"])), ("CNY", Decimal(100))
        )
        self.option("USDExchangeRate", "6.8")
        self.execute_at(self.now)
        self.assertEqual({c.args[3] for c in self.send.call_args_list}, {7352941})
        self.assertEqual(schedules.claim_due(self.now), [])

    def test_explicit_legacy_api_after_upgrade_still_uses_fixed_units(self):
        legacy = {k: v for k, v in self.rule.items() if k not in ("currency", "amount")}
        schedules.save_rule(
            "admin",
            {**legacy, "amount_yuan": "2.469134"},
            now=self.now - timedelta(hours=1),
        )
        self.option("USDExchangeRate", "0")
        self.option("QuotaPerUnit", "1000000")
        self.execute_at(self.now)
        self.assertEqual({c.args[3] for c in self.send.call_args_list}, {1234567})
